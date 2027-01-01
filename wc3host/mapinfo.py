"""What a map file says about itself: name, author, players and teams."""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

from .mpq import Archive
from .protocol import plain
from .system import CLOUD_ONLY


# Anybody can write any link into a map, so only pages of these sites are ever offered.
_SITES = (("Hive Workshop", r"hiveworkshop\.com/(?:threads|resources|bundles|repositories)/[\w.%/-]+"),
          ("Epic War", r"epicwar\.com/maps/\d+"),
          ("W3Reforged", r"maps\.w3reforged\.com/[\w.%/-]+"),
          ("wc3maps.com", r"wc3maps\.com/map/[\w.%/-]+"),
          ("Discord", r"discord\.gg/[\w-]+|discord\.com/invite/[\w-]+"))


def find_page(text: str) -> tuple[str, str] | None:
    """(site, address) of the download page or Discord that a map's description names."""
    for site, pattern in _SITES:
        found = re.search(rf"(?<![\w.@/-])(?:https?://)?(?:www\.)?({pattern})", text, re.I)
        if found:
            return site, "https://" + ("www." if site in ("Hive Workshop", "Epic War") else "") \
                + found[1].rstrip(".-")
    return None


@dataclass(frozen=True)
class MapInfo:
    title: str = ""
    author: str = ""
    players: int = 0  # slots for humans
    teams: tuple[tuple[str, int], ...] = field(default=())  # (name, slots for humans)
    page: tuple[str, str] | None = None  # (site, address) where the author publishes it

    @property
    def layout(self) -> str:
        """'3v3', 'free for all' or ''."""
        sizes = [size for _name, size in self.teams if size]
        if len(sizes) < 2:
            return ""
        if len(sizes) > 2 and max(sizes) == 1:
            return "free for all"
        return "v".join(map(str, sizes)) if len(sizes) <= 6 else f"{len(sizes)} teams"


class _Reader:
    def __init__(self, data: bytes, at: int = 0):
        self.data, self.at = data, at

    def ints(self, count: int) -> tuple[int, ...]:
        values = struct.unpack_from(f"<{count}I", self.data, self.at)
        self.at += count * 4
        return values

    def int(self) -> int:
        return self.ints(1)[0]

    def text(self) -> str:
        end = self.data.index(0, self.at)
        piece, self.at = self.data[self.at:end], end + 1
        return piece.decode("utf-8", "replace")

    def texts(self, count: int) -> list[str]:
        return [self.text() for _ in range(count)]


def _strings(raw: bytes | None) -> dict[int, str]:
    """war3map.wts: the texts that TRIGSTR_ references point to."""
    text = (raw or b"").decode("utf-8-sig", "replace")
    return {int(n): body.strip() for n, body in
            re.findall(r"STRING\s+(\d+)\s*(?://[^\n]*\n\s*)*\{(.*?)\r?\n?\}", text, re.S)}


def parse_info(data: bytes, strings: dict[int, str]) -> MapInfo:
    def resolve(text: str) -> str:
        found = re.fullmatch(r"TRIGSTR_0*(\d+)[a-z]?", text.strip(), re.I)
        return plain(strings.get(int(found[1]), "") if found else text)

    r = _Reader(data)
    version, *_ = r.ints(3)
    if not 8 <= version <= 64:
        raise ValueError(f"unknown map version {version}")
    if version >= 28:
        r.ints(4)
    title, author, description, _suggested = (resolve(t) for t in r.texts(4))
    page = find_page(description)
    r.at += 8 * 4 + 4 * 4 + 2 * 4
    flags = r.int()
    # What follows differs per version, so look for the one place where a valid
    # player and team table can be read.
    layouts = ((0, 4), (4, 4), (0, 2), (4, 2)) if version >= 31 else ((0, 2),)
    for start in range(r.at, len(data) - 40):
        if not 1 <= data[start] <= 28 or data[start + 1:start + 4] != b"\0\0\0":
            continue
        for before, after in layouts:
            try:
                slots, teams = _sides(_Reader(data, start), before, after)
            except (ValueError, struct.error, IndexError):
                continue
            named = tuple((resolve(name), size) for name, size in teams) if flags & 0x40 else ()
            return MapInfo(title, author, slots, named, page)
    return MapInfo(title, author, page=page)


def _sides(r: _Reader, before: int, after: int) -> tuple[int, list[tuple[str, int]]]:
    """`before`: bytes between name and position. `after`: numbers behind the position."""
    everyone, humans = set(), set()
    for _ in range(r.int()):
        number, kind, race, fixed = r.ints(4)
        if number > 27 or number in everyone or not 1 <= kind <= 4 or race > 4 or fixed > 0xFF:
            raise ValueError("player")
        everyone.add(number)
        r.text()
        r.at += before
        if not all(abs(v) < 1e6 for v in struct.unpack_from("<2f", r.data, r.at)):
            raise ValueError("position")
        r.at += 2 * 4 + after * 4
        if kind == 1:
            humans.add(number)
    forces, count = [], r.int()
    if not 1 <= count <= 28:
        raise ValueError("team count")
    for _ in range(count):
        flags, members = r.ints(2)
        if flags > 0xFF:
            raise ValueError("team")
        forces.append((r.text(), sum(members >> n & 1 for n in humans)))
    return len(humans), forces


def _header(path: Path) -> MapInfo:
    """The short header in front of the archive, which protection tools leave alone."""
    with open(path, "rb") as f:
        raw = f.read(512)
    if raw[:4] != b"HM3W":
        return MapInfo()
    r = _Reader(raw, 8)
    title = plain(r.text())
    _flags, players = r.ints(2)
    return MapInfo("" if title.startswith("TRIGSTR") else title, "", players if players <= 24 else 0)


def read(path: Path) -> MapInfo:
    """Never raises: an unreadable map gives an empty answer."""
    try:
        basic = _header(path)
    except (OSError, ValueError, struct.error):
        basic = MapInfo()
    try:
        with Archive(path) as archive:
            raw = archive.read("war3map.w3i")
            if raw is None:
                return basic
            info = parse_info(raw, _strings(archive.read("war3map.wts")))
    except (OSError, ValueError, struct.error, IndexError):
        return basic
    return MapInfo(info.title or basic.title, info.author, info.players or basic.players, info.teams,
                   info.page)


_cache: dict[str, tuple[int, int, MapInfo]] = {}


def cached(path: Path) -> MapInfo:
    """Like read(), but does not download a map that is only in the cloud."""
    try:
        stat = path.stat()
    except OSError:
        return MapInfo()
    if getattr(stat, "st_file_attributes", 0) & CLOUD_ONLY:
        return MapInfo()
    key = str(path)
    stamp = (stat.st_mtime_ns, stat.st_size)
    entry = _cache.get(key)
    if entry is None or entry[:2] != stamp:
        info = read(path)
        _cache[key] = (*stamp, info)
        return info
    return entry[2]
