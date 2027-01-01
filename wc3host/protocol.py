"""Messages of Warcraft III's own menu websocket. No I/O here.

Field names follow what the 3.0.x client sends. Unknown or missing fields fall
back to harmless defaults so a game patch degrades features instead of crashing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

OBSERVER_TEAM = 24
SLOT_OPEN, SLOT_CLOSED, SLOT_TAKEN = 0, 1, 2
MAX_LOBBY_NAME_BYTES = 31
MAX_CHAT_BYTES = 240

OBSERVER_MODES = ["No observers", "Observers on defeat", "Referees", "Full observers"]
VISIBILITY_MODES = ["Default", "Hide terrain", "Map explored", "Always visible"]
SPEEDS = ["Slow", "Normal", "Fast"]
MENU_SCREENS = {"MAIN_MENU", "MULTIPLAYER_CUSTOM_GAMES_SETUP", "CUSTOM_LOBBIES"}


_MARKUP = re.compile(r"\|c[0-9a-f]{8}|\|[rn]", re.I)


def plain(text: Any) -> str:
    """Text without Warcraft's colour codes (|cffRRGGBB ... |r) and line breaks (|n)."""
    return " ".join(_MARKUP.sub(lambda m: " " if m[0].lower() == "|n" else "", str(text or "")).split())


def coloured(text: Any) -> list[tuple[str, str]]:
    """Split text at its colour codes: [(rrggbb or "", piece), ...]."""
    text, pieces, colour, at = str(text or ""), [], "", 0
    for code in _MARKUP.finditer(text):
        pieces.append((colour, text[at:code.start()]))
        at, kind = code.end(), code[0][1].lower()
        if kind == "c":
            colour = code[0][4:].lower()  # the first two digits are an unused alpha
        elif kind == "r":
            colour = ""
        else:
            pieces.append((colour, " "))
    pieces.append((colour, text[at:]))
    return [(c, piece) for c, piece in pieces if piece]


def _int(value: Any, default: int) -> int:
    return value if type(value) is int else default


@dataclass(frozen=True)
class Slot:
    index: int
    status: int
    kind: int  # 0 human, 1 computer
    team: int
    name: str
    player_id: int
    is_self: bool
    is_observer: bool
    region: str = ""
    color: int = 0
    race: int = 0
    handicap: int = 100
    team_locked: bool = False

    @classmethod
    def parse(cls, raw: dict) -> "Slot":
        team = _int(raw.get("team"), 255)
        return cls(
            index=int(raw["slot"]),
            status=int(raw["slotStatus"]),
            kind=_int(raw.get("slotType"), 0),
            team=team,
            name=str(raw.get("name") or "").strip(),
            player_id=_int(raw.get("id"), 255),
            is_self=bool(raw.get("isSelf")),
            is_observer=bool(raw.get("isObserver")) or team == OBSERVER_TEAM,
            region=str(raw.get("playerRegion") or ""),
            color=_int(raw.get("color"), 0),
            race=_int(raw.get("race"), 0),
            handicap=_int(raw.get("handicap"), 100),
            team_locked=raw.get("teamChangeEnabled") is False,
        )

    @property
    def human(self) -> bool:
        return self.status == SLOT_TAKEN and self.kind == 0

    @property
    def computer(self) -> bool:
        return self.status == SLOT_TAKEN and self.kind != 0

    @property
    def key(self) -> str:
        return self.name.casefold()


@dataclass(frozen=True)
class Lobby:
    name: str
    is_host: bool
    map_path: str
    map_name: str
    slots: tuple[Slot, ...]
    team_names: dict[int, str] = field(default_factory=dict)
    map_teams: tuple[str, ...] = ()  # names from the map file
    map_title: str = ""  # the map name with its colour codes
    private: bool | None = None

    @classmethod
    def parse(cls, raw: dict) -> "Lobby":
        map_data = raw.get("mapData") or {}
        team_data = raw.get("teamData") or {}
        names = {
            t["team"]: plain(t.get("name"))
            for t in team_data.get("teams") or []
            if isinstance(t, dict) and type(t.get("team")) is int
        }
        raw_private = raw.get("privateGame") if "privateGame" in raw else raw.get("isPrivate")
        return cls(
            name=str(raw.get("lobbyName") or ""),
            is_host=bool(raw.get("isHost")),
            map_path=str(map_data.get("mapPath") or ""),
            map_name=plain(map_data.get("mapName")),
            slots=tuple(Slot.parse(p) for p in raw.get("players") or []),
            team_names=names,
            map_title=str(map_data.get("mapName") or ""),
            private=raw_private if isinstance(raw_private, bool) else None,
        )

    @property
    def me(self) -> Slot | None:
        return next((s for s in self.slots if s.is_self), None)

    @property
    def players(self) -> list[Slot]:
        """Humans in playing (non-observer) slots, the host included."""
        return [s for s in self.slots if s.human and not s.is_observer]

    @property
    def humans(self) -> list[Slot]:
        return [s for s in self.slots if s.human]

    @property
    def open_slots(self) -> int:
        return sum(s.status == SLOT_OPEN and not s.is_observer for s in self.slots)

    @property
    def spare_slot(self) -> Slot | None:
        """The last open playing slot. Players who join take the first one."""
        free = [s for s in self.slots if s.status == SLOT_OPEN and not s.is_observer]
        return max(free, key=lambda s: s.index, default=None)

    @property
    def capacity(self) -> int:
        """Playing slots a human could hold."""
        return len(self.players) + self.open_slots

    @property
    def usable(self) -> bool:
        """False for the empty placeholder the client shows while creating."""
        me = self.me
        return me is not None and me.status == SLOT_TAKEN

    def team_label(self, team: int) -> str:
        if team == OBSERVER_TEAM:
            return "Observers"
        name = self.team_names.get(team, "")
        default = f"Team {team + 1}"
        # An unresolved reference into the map's text table is not a name.
        if name and name != default and not name.startswith("TRIGSTR_"):
            return name
        return (self.map_teams[team] if team < len(self.map_teams) else "") or default

    def by_name(self, name: str) -> Slot | None:
        key = name.casefold()
        return next((s for s in self.humans if s.key == key), None)

    def signature(self) -> tuple:
        return tuple((s.index, s.status, s.kind, s.team, s.player_id) for s in self.slots)


def short_name(name: str) -> str:
    return name.split("#", 1)[0]


def find_players(names: list[str], query: str) -> list[str]:
    """Names matching a typed query: the best tier that matches wins."""
    q = query.strip().casefold()
    if not q:
        return []
    tiers = (
        lambda n: n.casefold() == q,
        lambda n: short_name(n).casefold() == q,
        lambda n: n.casefold().startswith(q),
        lambda n: q in short_name(n).casefold(),
    )
    for test in tiers:
        found = [n for n in names if test(n)]
        if found:
            return found
    return []


def split_utf8(text: str, limit: int) -> list[str]:
    """Split text into chunks of at most `limit` UTF-8 bytes, at spaces if possible."""
    if limit < 1:
        return []
    text = "".join(c for c in text if c.isprintable()).strip()
    chunks: list[str] = []
    while text:
        head = text.encode()[:limit].decode(errors="ignore")
        if not head:
            text = text[1:].lstrip()
            continue
        if len(head) < len(text):
            space = head.rfind(" ")
            if space > len(head) // 2:
                head = head[:space]
        chunks.append(head.rstrip())
        text = text[len(head):].lstrip()
    return chunks


def has_online_listing(payload: dict) -> bool:
    """Only Battle.net listings carry a server region, so one proves we are online."""
    return any(
        isinstance(g, dict) and bool(g.get("region"))
        for g in payload.get("games") or []
    )


def create_lobby(
    *, path: str, name: str, speed: int, private: bool, password: str, lock_teams: bool,
    teams_together: bool, shared_control: bool, random_races: bool, random_hero: bool,
    observers: int, visibility: int,
) -> dict:
    payload = {
        # The client only accepts forward slashes here.
        "filename": path.replace("\\", "/"),
        "gameName": name,
        "gameSpeed": speed,
        "privateGame": private,
        "mapSettings": {
            "flagLockTeams": lock_teams,
            "flagPlaceTeamsTogether": teams_together,
            "flagFullSharedUnitControl": shared_control,
            "flagRandomRaces": random_races,
            "flagRandomHero": random_hero,
            "settingObservers": observers,
            "settingVisibility": visibility,
        },
    }
    if password:
        payload["password"] = password
    return payload
