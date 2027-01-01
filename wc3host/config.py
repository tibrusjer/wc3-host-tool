"""Profiles and settings, stored as one JSON file."""
from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path

from .maps import rating_group
from .protocol import MAX_LOBBY_NAME_BYTES


@dataclass
class Profile:
    """Everything that describes how one kind of game is hosted."""
    maps: list[str] = field(default_factory=list)  # hosted in rotation
    lobby_name: str = "{map} #{n}"
    counter: int = 1
    private: bool = False
    password: str = ""
    speed: int = 2
    observers: int = 0
    visibility: int = 0
    lock_teams: bool = True
    teams_together: bool = True
    shared_control: bool = False
    random_races: bool = False
    random_hero: bool = False
    host_seat: str = "play"  # play | observe
    leave_on_load: bool = False
    start_mode: str = "full"  # manual | players | full
    start_players: int = 8
    start_delay: int = 10
    auto_balance: bool = False
    rehost: bool = False
    rehost_delay: int = 15
    relist_minutes: int = 0  # without a new player, until the lobby is listed again; 0: never
    rating_group: str = ""  # empty: derived from the map name
    min_elo: int = 0
    min_games: int = 0
    welcome: str = "Welcome {name}! Type .help for commands."
    announcement: str = ""
    announcement_minutes: int = 3


# The standard text while ratings were always on.
_OLD_WELCOME = "Welcome {name}! Rating {elo} ({games} games). Type .help for commands."


@dataclass
class Settings:
    install_dir: str = ""
    maps_dir: str = ""
    command_prefix: str = "."
    player_commands: bool = True
    min_game_minutes: int = 3
    auto_apply_results: bool = False
    alerts: bool = True
    discord_url: str = ""
    ratings: bool = False  # Elo, balancing by it and entry limits; the host opts in
    split_modes: bool = True
    check_maps: bool = True
    check_app: bool = True
    favourites: list[str] = field(default_factory=list)  # map paths
    active_profile: str = "Default"
    window_width: int = 1180
    window_height: int = 760


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base, "WC3HostTool")


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _sanitize_profile(p: Profile) -> Profile:
    p.counter = _clamp(p.counter, 1, 999999)
    p.start_players = _clamp(p.start_players, 1, 24)
    p.start_delay = _clamp(p.start_delay, 0, 300)
    p.rehost_delay = _clamp(p.rehost_delay, 0, 600)
    p.relist_minutes = _clamp(p.relist_minutes, 0, 60)
    p.min_elo = _clamp(p.min_elo, 0, 10000)
    p.min_games = _clamp(p.min_games, 0, 10000)
    p.announcement_minutes = _clamp(p.announcement_minutes, 1, 60)
    if p.speed not in (0, 1, 2):
        p.speed = 2
    if p.observers not in (0, 1, 2, 3):
        p.observers = 0
    if p.visibility not in (0, 1, 2, 3):
        p.visibility = 0
    if p.host_seat not in ("play", "observe"):
        p.host_seat = "play"
    if p.start_mode not in ("manual", "players", "full"):
        p.start_mode = "full"
    return p


def _sanitize_settings(s: Settings) -> Settings:
    s.min_game_minutes = _clamp(s.min_game_minutes, 0, 120)
    s.command_prefix = s.command_prefix.strip()[:2]
    s.window_width = _clamp(s.window_width, 640, 4096)
    s.window_height = _clamp(s.window_height, 480, 2160)
    return s


def _load(cls, raw):
    """Build a dataclass from JSON, skipping unknown keys and wrong types."""
    obj = cls()
    if isinstance(raw, dict):
        for f in fields(cls):
            value = raw.get(f.name)
            if type(value) is type(getattr(obj, f.name)):
                if isinstance(value, list):
                    value = [x for x in value if isinstance(x, str)]
                setattr(obj, f.name, value)
    if isinstance(obj, Profile):
        return _sanitize_profile(obj)
    if isinstance(obj, Settings):
        return _sanitize_settings(obj)
    return obj


class Config:
    def __init__(self, folder: Path):
        self.path = folder / "config.json"
        self.settings = Settings()
        self.profiles: dict[str, Profile] = {"Default": Profile()}
        self.remembered: dict[str, Profile] = {}  # settings last used per map family
        folder.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text("utf-8"))
                self.settings = _load(Settings, raw.get("settings"))
                loaded = {str(k): _load(Profile, v) for k, v in raw.get("profiles", {}).items()}
                self.profiles = loaded or self.profiles
                for p in self.profiles.values():
                    if p.welcome == _OLD_WELCOME:
                        p.welcome = Profile().welcome
                self.remembered = {str(k): _load(Profile, v)
                                   for k, v in raw.get("remembered", {}).items()}
            except (ValueError, AttributeError):
                # Keep the unreadable file for the user instead of overwriting it.
                self.path.replace(self.path.with_suffix(".broken.json"))
        if self.settings.active_profile not in self.profiles:
            self.settings.active_profile = next(iter(self.profiles))

    @property
    def profile(self) -> Profile:
        return self.profiles[self.settings.active_profile]

    def choose(self, maps: list[str], players: int = 0) -> bool:
        """Host other maps. Another map brings back the settings last used with it.

        `players` is the size of a map never hosted before. True when settings changed.
        """
        p = self.profile
        old, new = (rating_group(Path(m[0]).stem) if m else "" for m in (p.maps, maps))
        if old:
            self.remembered[old] = replace(p, maps=[])
        p.maps = maps
        if not new or new == old:
            return False
        known = self.remembered.get(new)
        if known is None and not old:
            return False  # the first map: keep what was set up before choosing it
        if known is None:
            # Everything tied to the previous map starts afresh, the rest is kept.
            plain = Profile()
            known = replace(p, **{name: getattr(plain, name) for name in (
                "lobby_name", "counter", "password", "rating_group", "min_elo", "min_games",
                "welcome", "announcement")}, start_players=players or p.start_players)
        for f in fields(Profile):
            if f.name != "maps":
                setattr(p, f.name, getattr(known, f.name))
        return True

    def save(self) -> None:
        raw = {"settings": asdict(self.settings),
               "profiles": {k: asdict(v) for k, v in self.profiles.items()},
               "remembered": {k: asdict(v) for k, v in self.remembered.items()}}
        temp = self.path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(raw, indent=2, ensure_ascii=False), "utf-8")
            temp.replace(self.path)
        finally:
            temp.unlink(missing_ok=True)


NUMBER = " #{n}"  # at the end of a game name


def numbered(pattern: str, on: bool) -> str:
    """The pattern with or without a lobby number."""
    if on:
        return pattern if "{n}" in pattern else pattern.rstrip() + NUMBER
    return re.sub(r"\s*#?\{n\}", "", pattern)


def expand_lobby_name(pattern: str, number: int, map_title: str) -> str:
    """Fill in {n} and {map}. What is too long for the game is cut, but not the number."""
    if pattern.endswith(NUMBER):
        end = NUMBER.replace("{n}", str(number))
        start = expand_lobby_name(pattern.removesuffix(NUMBER), number, map_title)
        room = MAX_LOBBY_NAME_BYTES - len(end.encode())
        return (start.encode()[:room].decode(errors="ignore").strip() + end).strip()
    text = pattern.replace("{n}", str(number))
    room = MAX_LOBBY_NAME_BYTES - len(text.replace("{map}", "").encode())
    if "{map}" in text:
        title = map_title.replace("_", " ").encode()[:max(room, 0)].decode(errors="ignore").strip()
        text = text.replace("{map}", title, 1).replace("{map}", "")
    return text.encode()[:MAX_LOBBY_NAME_BYTES].decode(errors="ignore").strip()
