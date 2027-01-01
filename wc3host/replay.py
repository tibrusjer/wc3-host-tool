"""Reads who left a game, when and with which result from a replay (.w3g).

The game only reports whether the host won, and not on every map. The replay records
every departure. Anything unknown ends the scan and keeps what was read so far.
"""
from __future__ import annotations

import re
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

MAGIC = b"Warcraft III recorded game\x1a\0"
MAX_SIZE = 256 * 1024 * 1024
WON, LOST = 0x09, 0x08
EARLY = 180  # seconds before the end; at the end itself everybody leaves
# W3MMD, the statistics format shared by many maps: key "val:<n>", then the message.
_MMD = re.compile(rb"MMD\.Dat\0val:\d+\0([^\0]{1,250})\0")

_CODE = re.compile(r"[A-Z]\d{6}")  # statistics about single units and items
CLOUD_ONLY = 0x00400000 | 0x00001000


def clock_text(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02}"


@dataclass
class Leave:
    name: str
    at: float  # seconds after the start
    reason: int
    result: int


@dataclass
class Replay:
    game: str = ""
    players: dict[str, int] = field(default_factory=dict)  # name: team, observers excluded
    leaves: list[Leave] = field(default_factory=list)
    length: float = 0
    flags: dict[str, str] = field(default_factory=dict)  # name: winner, loser, drawer...
    scores: dict[str, float] = field(default_factory=dict)
    stats: dict[str, dict[str, float | str]] = field(default_factory=dict)  # by player

    @property
    def mode(self) -> str:
        """The game mode, when the map records one and everybody has the same."""
        for key in dict.fromkeys(k for mine in self.stats.values() for k in mine):
            if "mode" in key.casefold().split():
                values = {mine[key] for mine in self.stats.values() if key in mine}
                value = values.pop()
                return value if not values and isinstance(value, str) else ""
        return ""

    def winners(self) -> set[str]:
        """Players on the winning side, or nobody when the replay does not say."""
        won = {n for n, flag in self.flags.items() if flag == "winner"}
        won = won or {l.name for l in self.leaves if l.result == WON}
        if won:
            return won
        lost = ({n for n, flag in self.flags.items() if flag == "loser"}
                or {l.name for l in self.leaves if l.result == LOST})
        left = {t for n, t in self.players.items() if n not in lost}
        if lost and len(left) == 1:
            return {n for n, t in self.players.items() if t in left}
        # A final score names the winner only if one whole team beats all others.
        if self.scores and set(self.scores) == set(self.players):
            teams: dict[int, list[float]] = {}
            for name, team in self.players.items():
                teams.setdefault(team, []).append(self.scores[name])
            order = sorted(teams, key=lambda t: min(teams[t]), reverse=True)
            if len(order) > 1 and min(teams[order[0]]) > max(max(teams[t]) for t in order[1:]):
                return {n for n, t in self.players.items() if t == order[0]}
        return set()

    def early_leavers(self) -> list[Leave]:
        """Players who left at least three minutes before the end, first one first."""
        return sorted((l for l in self.leaves if l.at <= self.length - EARLY), key=lambda l: l.at)


def _inflate(raw: bytes) -> bytes:
    if not raw.startswith(MAGIC):
        raise ValueError("not a Warcraft III replay")
    header, _packed, _version, total, blocks = struct.unpack_from("<5I", raw, 0x1C)
    build = struct.unpack_from("<I", raw, 0x34)[0]
    if total > MAX_SIZE or blocks > 1_000_000:
        raise ValueError("replay too large")
    wide, at, out = build >= 10032, header, bytearray()
    for _ in range(blocks):
        size, plain = struct.unpack_from("<II" if wide else "<HH", raw, at)
        at += 12 if wide else 8
        # Blocks are flushed, not finished, so a decompress object is needed.
        out += zlib.decompressobj().decompress(raw[at:at + size], max(plain, 1))
        at += size
        if len(out) > MAX_SIZE:
            raise ValueError("replay too large")
    return bytes(out[:total])


class _Reader:
    def __init__(self, data: bytes, at: int):
        self.data, self.at = data, at

    def text(self) -> bytes:
        end = self.data.index(0, self.at)
        piece, self.at = self.data[self.at:end], end + 1
        return piece

    def player(self) -> tuple[int, str]:
        number = self.data[self.at + 1]
        self.at += 2
        name = self.text().decode("utf-8", "replace")
        self.at += 1 + self.data[self.at]
        return number, name


def parse(raw: bytes) -> Replay:
    """Raises ValueError for anything that is not a readable replay."""
    try:
        return _parse(_inflate(raw))
    except (IndexError, struct.error, zlib.error) as error:
        raise ValueError(f"unreadable replay: {error}") from error


def _parse(data: bytes) -> Replay:
    r, names = _Reader(data, 4), {}
    number, name = r.player()
    names[number] = name
    replay = Replay(game=r.text().decode("utf-8", "replace"))
    r.text()
    r.text()  # encoded settings
    r.at += 12
    while data[r.at] == 0x16:
        number, name = r.player()
        names[number] = name
        r.at += 4
    while data[r.at] in (0x38, 0x39):
        r.at += 6 + struct.unpack_from("<I", data, r.at + 2)[0]
    if data[r.at] != 0x19:
        raise ValueError("no slot table")
    size, count = struct.unpack_from("<HB", data, r.at + 1)
    for slot in range(count):
        number, _download, status, computer, team = data[r.at + 4 + slot * 9:][:5]
        if status == 2 and not computer and team != 24 and number in names:
            replay.players[names[number]] = team
    r.at += 3 + size
    _actions(data, r.at, names, replay)
    _statistics(data[r.at:], replay)
    return replay


def _actions(data: bytes, at: int, names: dict[int, str], replay: Replay) -> None:
    fixed = {0x1A: 5, 0x1B: 5, 0x1C: 5, 0x23: 11, 0x2F: 9}
    clock = 0
    try:
        while at < len(data):
            kind = data[at]
            if kind in (0x1E, 0x1F):
                length, elapsed = struct.unpack_from("<HH", data, at + 1)
                clock += elapsed
                at += 3 + length
            elif kind == 0x17:
                reason, number, result = struct.unpack_from("<IBI", data, at + 1)
                name = names.get(number)
                if name in replay.players:
                    replay.leaves.append(Leave(name, clock / 1000, reason, result))
                at += 14
            elif kind == 0x20:
                at += 4 + struct.unpack_from("<H", data, at + 2)[0]
            elif kind == 0x22:
                at += 2 + data[at + 1]
            elif kind in fixed:
                at += fixed[kind]
            else:
                break
    except (IndexError, struct.error):
        pass  # cut off; keep what was read
    replay.length = clock / 1000


def _statistics(actions: bytes, replay: Replay) -> None:
    people: dict[str, str] = {}
    for found in _MMD.finditer(actions):
        words = re.split(r"(?<!\\) ", found[1].decode("utf-8", "replace"))
        if words[:2] == ["init", "pid"] and len(words) > 3:
            people[words[2]] = " ".join(words[3:]).replace("\\ ", " ")
        name = people.get(words[1]) if len(words) > 2 else None
        if name not in replay.players:
            continue
        if words[0] == "FlagP":
            replay.flags[name] = words[2]
        elif words[0] == "VarP" and len(words) > 4 and not _CODE.search(words[2]):
            _variable(replay, name, *(w.replace("\\ ", " ") for w in words[2:5]))


def _variable(replay: Replay, name: str, key: str, how: str, text: str) -> None:
    mine = replay.stats.setdefault(name, {})
    if text.startswith('"'):
        mine[key] = text.strip('"')
        return
    try:
        value = float(text)
    except ValueError:
        return
    if not abs(value) < 1e8:
        return  # an object's internal number
    before = mine.get(key, 0.0)
    if how in ("+=", "-=") and isinstance(before, float):
        value = before + value if how == "+=" else before - value
    mine[key] = value
    if key == "score":
        replay.scores[name] = value


def find_for(folder: Path, lobby: str, members: set[str], since: float) -> Replay | None:
    """The replay of a game that began at `since`, among each account's latest replay."""
    for path in folder.glob("*/Replays/LastReplay.w3g"):
        try:
            if path.stat().st_mtime < since:
                continue
            replay = read(path)
        except (OSError, ValueError):
            continue  # still being written, or another format
        if replay.game == lobby and members & {n.casefold() for n in replay.players}:
            return replay
    return None


def find_saved(folder: Path, lobby: str, members: set[str], since: float) -> Replay | None:
    """Like find_for, for an earlier game: among the replays saved in the hours after it began."""
    for path in folder.glob("*/Replays/Autosaved/Multiplayer/*.w3g"):
        try:
            info = path.stat()
            if (not since < info.st_mtime < since + 4 * 3600
                    or getattr(info, "st_file_attributes", 0) & CLOUD_ONLY):
                continue
            replay = read(path)
        except (OSError, ValueError):
            continue
        if replay.game == lobby and members & {n.casefold() for n in replay.players}:
            return replay
    return None


def read(path: Path) -> Replay:
    return parse(path.read_bytes())
