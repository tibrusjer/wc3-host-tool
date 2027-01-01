"""The host: a state machine fed with game messages and clock ticks. No Qt, no sockets."""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Callable

from . import balance, commands, mapinfo, protocol
from .config import Config, Profile, expand_lobby_name
from .maps import rating_group
from .protocol import Lobby, Slot
from .replay import Leave, Replay, clock_text
from .store import MODE, Store


class Phase(Enum):
    OFFLINE = "Warcraft III not connected"
    IDLE = "Connected"
    WAITING = "Waiting for the Battle.net menu"
    CREATING = "Creating lobby"
    LOBBY = "In lobby"
    STARTING = "Starting game"
    INGAME = "Game in progress"
    COOLDOWN = "Next lobby soon"


CREATE_TIMEOUT = 20
CREATE_ATTEMPTS = 3
START_TIMEOUT = 30
PROBE_EVERY = 10
TRY_ANYWAY = 6  # seconds to wait for proof of being online
CHAT_GAP = 0.5
RETRY_KICK = 4
KICK_ATTEMPTS = 5
STEP_TIMEOUT = 3
STEP_ATTEMPTS = 3
BALANCE_TIMEOUT = 40
HOLD_AFTER_CANCEL = 8
GAME_COUNTDOWN = 5  # seconds the game itself counts down after LobbyStart
SCORE_WINDOW = 30
RELIST_ATTEMPTS = 8


@dataclass
class Kick:
    name: str
    ban: bool
    sent: float = 0
    attempts: int = 0


@dataclass
class Balancing:
    target: dict[str, int]
    then_start: bool
    deadline: float
    step: tuple | None = None
    sent: float = 0
    attempts: int = 0


@dataclass
class Relist:
    """Closing and opening a slot, so that the game lists the lobby again."""
    sent: float
    slot: int | None = None  # None: waiting for a fresh roster to choose from
    closed: bool = False  # confirmed by the game
    opened: bool = False  # asked for
    attempts: int = 0


class Engine:
    def __init__(self, config: Config, store: Store, send: Callable[[str, dict], None],
                 clock: Callable[[], float] = time.monotonic):
        self.config, self.store, self._send, self.clock = config, store, send, clock
        # UI hooks
        self.on_log: Callable[[str], None] = lambda text: None
        self.on_chat: Callable[[str, str], None] = lambda sender, text: None
        self.on_games: Callable[[], None] = lambda: None
        self.on_ratings: Callable[[], None] = lambda: None
        self.on_lists: Callable[[], None] = lambda: None  # bans or admins changed

        self.on_alert: Callable[[str, str], None] = lambda title, text: None
        self.on_milestone: Callable[[str], None] = lambda kind: None  # "open" or "nearly"
        self.on_early_leavers: Callable[[list[Leave], float], None] = lambda leaves, length: None
        self.on_game_over: Callable[[int], None] = lambda game_id: None

        self.phase = Phase.OFFLINE
        self.hosting = False
        self.lobby: Lobby | None = None
        self.self_name = ""
        self.auto_start: str | int | None = None  # None, "full" or a player count
        self.auto_balance = False
        self.start_at: float | None = None
        self.until = 0.0  # end of COOLDOWN

        self._since = 0.0
        self._online = False  # announced once at sign-in, so remembered from then on
        self._next_probe = 0.0
        self._probes = 0
        self._failures = 0
        self._retry_at = 0.0
        self._map_index = 0
        self._finished_name: str | None = None
        self._resume_game = False
        self._locked = False
        self._left = False
        self._start_players: set[str] = set()
        self._auto_started = False
        self._hold_until = 0.0
        self._game_id: int | None = None
        self._game_began = 0.0
        self._game_left = False
        self._report_proven = False
        self._score_until = 0.0
        self._reset_lobby_state()

    # Small helpers -------------------------------------------------------
    @property
    def profile(self) -> Profile:
        return self.config.profile

    @property
    def ratings(self) -> bool:
        return self.config.settings.ratings

    def set_winner(self, game_id: int, team: int) -> None:
        self.store.rate(game_id, team, count=self.ratings)
        self.on_ratings()

    @property
    def managing(self) -> bool:
        """True when we are host of the open lobby and may change it."""
        return self.phase is Phase.LOBBY and self.lobby is not None and self.lobby.is_host

    @property
    def group(self) -> str:
        """Ratings are kept per map family."""
        path = self.lobby.map_path if self.lobby else self._map()
        if not path:
            return ""
        base = self._group_of(path)
        return self._with_mode(base, self.store.last_mode(base))  # the mode is known afterwards

    def _with_mode(self, base: str, mode: str) -> str:
        custom = self.profile.rating_group.strip().casefold()
        split = self.config.settings.split_modes and mode and base != custom
        return f"{base}{MODE}{mode.casefold()}" if split else base

    def _group_of(self, path: str) -> str:
        own = {Path(m).name.casefold() for m in self.profile.maps}
        name = path.replace("\\", "/").rsplit("/", 1)[-1]
        custom = self.profile.rating_group.strip().casefold()
        return custom if custom and name.casefold() in own else rating_group(name)

    def _map_info(self, path: str) -> mapinfo.MapInfo:
        name = path.replace("\\", "/").rsplit("/", 1)[-1].casefold()
        mine = next((m for m in self.profile.maps if Path(m).name.casefold() == name), None)
        return mapinfo.cached(Path(mine)) if mine else mapinfo.MapInfo()

    def _map(self) -> str:
        maps = self.profile.maps
        return maps[self._map_index % len(maps)] if maps else ""

    def _set(self, phase: Phase) -> None:
        self.phase, self._since = phase, self.clock()

    def _reset_lobby_state(self) -> None:
        self._known: dict[str, str] = {}
        self._welcome: dict[str, float] = {}
        self._kicks: dict[str, Kick] = {}
        self._chat: deque[str] = deque(maxlen=40)
        self._echo: deque[str] = deque(maxlen=60)
        self._next_chat = 0.0
        self._balancing: Balancing | None = None
        self._balanced_for: set[str] = set()
        self._told_full = self._told_nearly = False
        self._observe_tries = 0
        self._observe_at = 0.0
        self._relist: Relist | None = None
        self._relist_failed = self._relisted = False
        self._quiet_since = self.clock()
        self._next_announcement = self.clock() + self.profile.announcement_minutes * 60
        self.start_at = None

    def status(self) -> str:
        now = self.clock()
        if self.phase is Phase.COOLDOWN:
            return f"Next lobby in {max(0, round(self.until - now))} s"
        if self.phase is Phase.WAITING and now - self._since > 30:
            return "Waiting: open Warcraft III's custom game list and check you are online"
        if self.phase is Phase.LOBBY and self.lobby:
            if not self.lobby.is_host:
                return "In another player's lobby (view only)"
            if self._balancing:
                return "Balancing teams"
            if self.start_at is not None:
                return f"Starting in {max(0, round(self.start_at - now)) + GAME_COUNTDOWN} s"
            if self.auto_start == "full":
                return f"Starts when full ({self.lobby.open_slots} open)"
            if self.auto_start:
                return f"Starts at {self.auto_start} players ({len(self.lobby.players)} now)"
            return "Lobby open, manual start"
        return self.phase.value

    # Connection ----------------------------------------------------------
    def connected(self) -> None:
        self.on_log("Connected to Warcraft III")
        if self._resume_game:
            self._set(Phase.INGAME)
        elif self.hosting:
            self._wait_for_menu()
        else:
            self._set(Phase.IDLE)
        self._send("SendGameLobbySetup", {})

    def disconnected(self) -> None:
        if self.phase is Phase.OFFLINE:
            return
        self.on_log("Warcraft III disconnected")
        if self.hosting:
            self.on_alert("Hosting interrupted", "The connection to Warcraft III was lost.")
        self._online = False
        self._resume_game = self.phase is Phase.INGAME
        if not self._resume_game:
            self.lobby = None
        self._reset_lobby_state()
        self._set(Phase.OFFLINE)

    # Host controls -------------------------------------------------------
    def start_hosting(self) -> str | None:
        """Begin auto-hosting. Returns a problem for the user, or None."""
        if self.phase is Phase.OFFLINE:
            return "Warcraft III is not connected."
        maps = self.profile.maps
        if not maps:
            return "Choose at least one map first."
        missing = [m for m in maps if not Path(m).is_file()]
        if missing:
            return f"Map not found: {missing[0]}"
        if self.phase is Phase.LOBBY and self.lobby and not self.lobby.is_host:
            return "Leave the lobby you are in first."
        self.hosting, self._failures, self._retry_at = True, 0, 0.0
        if self.managing:
            self._arm_from_profile()
            self.on_log("Hosting: using the lobby that is already open")
        elif self.phase is Phase.INGAME:
            self.on_log("Hosting starts after the current game")
        elif self.phase is Phase.IDLE:
            self.on_log("Hosting started")
            self._wait_for_menu()
        return None

    def stop_hosting(self, close_lobby: bool = False) -> None:
        if self.hosting:
            self.on_log("Hosting stopped")
        self.hosting = False
        self.cancel_auto()
        if self.phase in (Phase.WAITING, Phase.COOLDOWN):
            self._set(Phase.IDLE)
        elif self.phase is Phase.CREATING:
            if close_lobby:
                self._send("LeaveGame", {})
            self._set(Phase.IDLE)
        elif close_lobby and self.lobby and self.phase in (Phase.LOBBY, Phase.STARTING):
            if self.phase is Phase.STARTING:
                self._send("LobbyCancel", {})
            self._send("LeaveGame", {})

    def cancel_auto(self) -> None:
        """Back to manual: no automatic balance or start, and stop a running countdown."""
        self.auto_start, self.auto_balance = None, False
        self._balancing, self.start_at = None, None
        if self.phase is Phase.STARTING and not self._locked and self.lobby and self.lobby.is_host:
            self._send("LobbyCancel", {})

    def start_now(self) -> bool:
        if not self.managing or not self.lobby.players:
            return False
        self._start(auto=False)
        return True

    def leave_game(self) -> None:
        if self.phase is Phase.INGAME:
            self._send("LeaveGame", {})

    def balance_now(self, then_start: bool = False) -> bool:
        """Start moving players. False when the lobby has nothing to balance."""
        if not self.ratings:
            return False
        if not self.managing:
            return False
        group = self.group
        elo = {p.name: self.store.rating(p.name, group).elo for p in self.lobby.players}
        target = balance.plan(self.lobby, elo)
        if not target or balance.next_step(self.lobby, target) is None:
            return False
        self._balancing = Balancing(target, then_start, self.clock() + BALANCE_TIMEOUT)
        self._balance_step()
        return True

    def say(self, text: str) -> None:
        if self.phase in (Phase.LOBBY, Phase.STARTING) and self.lobby:
            self._chat.extend(protocol.split_utf8(text, protocol.MAX_CHAT_BYTES))

    def kick(self, name: str, reason: str = "", ban: bool = False) -> bool:
        slot = self.lobby.by_name(name) if self.managing else None
        if slot is None or slot.is_self:
            return False
        if slot.key not in self._kicks:
            self._kicks[slot.key] = Kick(slot.name, ban, sent=self.clock())
            self.on_log(f"Removing {slot.name}" + (f": {reason}" if reason else ""))
            if reason:
                self.say(f"Removing {protocol.short_name(slot.name)}: {reason}")
            # Slot numbers can be stale; the kick goes out with the next fresh roster.
            self._send("SendGameLobbySetup", {})
        return True

    def ban(self, name: str, reason: str = "", by: str = "") -> None:
        self.store.ban(name, reason, by)
        self.on_log(f"Banned {name}" + (f": {reason}" if reason else ""))
        self.kick(name, reason or "banned", ban=True)
        self.on_lists()

    def swap(self, a: str, b: str) -> bool:
        if not self.managing:
            return False
        self._send_chat(f"!swap {a} {b}")
        return True

    def slot_command(self, command: str, index: int, **extra) -> bool:
        """OpenSlot, CloseSlot, SetTeam or SetComputerSlot."""
        if not self.managing:
            return False
        slot = next((s for s in self.lobby.slots if s.index == index), None)
        if slot is None:
            return False
        if command != "SetTeam" and (slot.is_self or slot.human):
            return False  # these would throw the player or host out
        self._send(command, {"slot": index, **extra})
        self._send("SendGameLobbySetup", {})
        return True

    # Messages from the game ----------------------------------------------
    def handle(self, message: dict) -> None:
        kind = message.get("messageType")
        payload = message.get("payload")
        payload = payload if isinstance(payload, dict) else {}
        handler = {
            "SetGlueScreen": self._on_screen,
            "GameLobbySetup": self._on_lobby,
            "ChatMessage": self._on_chat_message,
            "LobbyCountdown": self._on_countdown,
            "MultiplayerGameLeave": self._on_leave,
            "MultiplayerGameCreateStarted": self._on_create_started,
            "MultiplayerGameCreateResult": self._on_create_result,
            "GameList": self._on_game_list,
            "GameListUpdate": self._on_game_list_update,
            "OnNetProviderChanged": self._on_provider,
            "OnNetProviderInitialized": self._on_provider,
            "LoggedOut": self._on_logged_out,
            "UpdateUserInfo": self._on_user,
            "UpdateScoreInfo": self._on_score,
            "GameClosed": lambda _p: self._game_over(),
        }.get(kind)
        if handler:
            handler(payload)

    def _on_user(self, payload: dict) -> None:
        user = payload.get("user")
        if isinstance(user, dict):
            self.self_name = str(user.get("battleTag") or self.self_name)

    def _on_screen(self, payload: dict) -> None:
        screen = payload.get("screen")
        if screen == "LOADING_SCREEN":
            self._game_started()
        elif screen == "SCORE_SCREEN":
            self._game_over()
        elif screen == "GAME_LOBBY":
            self._finished_name = None
            self._send("SendGameLobbySetup", {})
        elif screen in protocol.MENU_SCREENS:
            self._game_over()
            if self.phase in (Phase.LOBBY, Phase.STARTING):
                self._lobby_lost()

    # Creating ------------------------------------------------------------
    def _wait_for_menu(self) -> None:
        self._set(Phase.WAITING)
        self._probes, self._next_probe = 0, 0.0

    def _probe(self) -> None:
        self._next_probe = self.clock() + PROBE_EVERY
        self._probes += 1
        if self._probes > 1:
            self._send("InitializeNetProvider", {})
        self._send("SendGameListing", {})
        self._send("GetGameList", {})

    def _on_game_list(self, payload: dict) -> None:
        if self.phase is not Phase.WAITING:
            return
        self._online |= protocol.has_online_listing(payload)
        if self._online:
            self._create()
        elif self._probes == 1:  # an empty or LAN list: ask the client to go online
            self._probes += 1
            self._send("InitializeNetProvider", {})

    def _on_game_list_update(self, _payload: dict) -> None:
        """Changes to single games are only sent while the online list is open to us."""
        self._online = True
        if self.phase is Phase.WAITING and self._probes:
            self._create()

    def _on_provider(self, payload: dict) -> None:
        info = payload.get("message")
        if "providerId" in payload:
            self._online = payload["providerId"] == "BNET"
        elif isinstance(info, dict) and isinstance(info.get("isOnline"), bool):
            self._online = info["isOnline"]
        if self._online and self.phase is Phase.WAITING and self._probes:
            self._create()

    def _on_logged_out(self, _payload: dict) -> None:
        self._online = False
        if self.phase is Phase.WAITING:
            self.on_log("Warcraft III is signed out. Sign in to Battle.net to host.")

    def _create(self) -> None:
        if not self.hosting or self.lobby or self.clock() < self._retry_at:
            return
        p, path = self.profile, self._map()
        if not path or not Path(path).is_file():
            self.on_log(f"Map not found: {path or '(none chosen)'}")
            self.stop_hosting()
            return
        name = expand_lobby_name(p.lobby_name, p.counter, Path(path).stem)
        if not name:
            name = expand_lobby_name("{map}", p.counter, Path(path).stem)
        self._finished_name = None
        self._set(Phase.CREATING)
        self.on_log(f"Creating lobby “{name}”")
        self._send("CreateLobby", protocol.create_lobby(
            path=path, name=name, speed=p.speed, private=p.private, password=p.password,
            lock_teams=p.lock_teams, teams_together=p.teams_together,
            shared_control=p.shared_control, random_races=p.random_races,
            random_hero=p.random_hero, observers=p.observers, visibility=p.visibility))

    def _on_create_started(self, _payload: dict) -> None:
        self._finished_name = None

    def _on_create_result(self, payload: dict) -> None:
        self._finished_name = None
        if self.phase is not Phase.CREATING:
            return
        if (payload.get("details") or {}).get("success"):
            self._send("SendGameLobbySetup", {})
        else:
            self._create_failed("Warcraft III refused to create the lobby")

    def _create_failed(self, why: str) -> None:
        self._failures += 1
        self.on_log(f"{why} (attempt {self._failures} of {CREATE_ATTEMPTS})")
        if self._failures >= CREATE_ATTEMPTS:
            self.on_log("Giving up. Check the map, the lobby name and your connection.")
            self.on_alert("Hosting stopped", "Warcraft III did not create the lobby.")
            self.stop_hosting()
        else:
            self._wait_for_menu()
            self._retry_at = self.clock() + 5
            self._next_probe = self._retry_at

    # Lobby ---------------------------------------------------------------
    def _on_lobby(self, payload: dict) -> None:
        try:
            lobby = Lobby.parse(payload)
        except (KeyError, TypeError, ValueError) as error:
            self.on_log(f"Could not read the lobby ({error!r}); the game may have been patched")
            return
        if not lobby.usable or self.phase in (Phase.INGAME, Phase.OFFLINE):
            return
        if lobby.me and lobby.me.name:
            self.self_name = lobby.me.name
        if self.phase not in (Phase.LOBBY, Phase.STARTING):
            # After a match the client keeps reporting the lobby that started it.
            if lobby.name == self._finished_name:
                return
            self._enter_lobby(lobby)
        elif self.lobby and lobby.name != self.lobby.name:
            self._enter_lobby(lobby)
        names = tuple(name for name, _size in self._map_info(lobby.map_path).teams)
        self.lobby = replace(lobby, map_teams=names)
        self._roster_changed()

    def _enter_lobby(self, lobby: Lobby) -> None:
        created = self.phase is Phase.CREATING and lobby.is_host
        self._reset_lobby_state()
        self._left = False
        self.lobby = lobby
        self._failures = 0
        self._finished_name = None
        self._set(Phase.LOBBY)
        self.auto_start, self.auto_balance = None, False
        self.on_log(f"Lobby “{lobby.name}” is open" if lobby.is_host
                    else f"Joined lobby “{lobby.name}”")
        if created:
            self.profile.counter += 1
            self.config.save()
            self.on_milestone("open")
        else:
            # Don't spam welcome messages to players already seated when reconnecting.
            self._known = {s.key: s.name for s in lobby.humans if s.name}
        if self.hosting and lobby.is_host:
            self._arm_from_profile()

    def _arm_from_profile(self) -> None:
        p = self.profile
        self.auto_balance = p.auto_balance and self.ratings
        self.auto_start = {"full": "full", "players": p.start_players}.get(p.start_mode)

    def _roster_changed(self) -> None:
        now, lobby = self.clock(), self.lobby
        present = {s.key: s for s in lobby.humans if s.name}
        for key, slot in present.items():
            if key not in self._known:
                if not slot.is_self:
                    self.on_log(f"{slot.name} joined{self._about(slot.name)}")
                    self._welcome[key] = now + 1.5
                    self._quiet_since = now
        for key in self._known.keys() - present.keys():
            self.on_log(f"{self._known[key]} left")
            self._welcome.pop(key, None)
        self._known = {key: slot.name for key, slot in present.items()}
        for key in [k for k in self._kicks if k not in present]:
            del self._kicks[key]

        if self.phase is Phase.STARTING:
            playing = {s.key for s in lobby.players}
            if self._auto_started and not self._locked and self._start_players - playing:
                self._send("LobbyCancel", {})
            return
        if not lobby.is_host:
            return
        for slot in present.values():
            self._check_entry(slot)
        self._send_kicks(fresh=True)
        self._relist_step()
        self._check_filling()
        self._balance_step()

    def _about(self, name: str) -> str:
        """What we know of a player, for the line that says they joined."""
        h, parts = self.store.history(name), []
        if h.games:
            parts.append(f"played {h.games}x, last {time.strftime('%d %b', time.localtime(h.last))}")
        if h.left_early:
            parts.append(f"left early {h.left_early}x")
        if h.note:
            parts.append(h.note)
        return f" ({'; '.join(parts)})" if parts else ""

    # Listing again -------------------------------------------------------
    @property
    def _slot_held(self) -> bool:
        """One slot is closed only for a moment, so the lobby is not as full as it looks."""
        return self._relist is not None and self._relist.slot is not None

    def _may_relist(self, now: float) -> bool:
        minutes = self.profile.relist_minutes
        return bool(self.hosting and minutes and not self.profile.private and not self._relist_failed
                    and now - self._quiet_since >= minutes * 60
                    and self.lobby.open_slots >= 2  # a player who joins meanwhile finds a place
                    and not self._kicks and not self._balancing and self.start_at is None)

    def _tick_relist(self, now: float) -> None:
        job = self._relist
        if job is None:
            if self._may_relist(now):
                # Closing a slot throws out who is in it, so look at the newest roster first.
                self._relist = Relist(now)
                self._send("SendGameLobbySetup", {})
        elif now - job.sent >= STEP_TIMEOUT:
            job.attempts += 1
            job.sent = now
            if job.attempts >= RELIST_ATTEMPTS:
                self._relist, self._relist_failed = None, True
                slot = next((s for s in self.lobby.slots if s.index == job.slot), None)
                self.on_log(f"Slot {job.slot + 1} could not be opened again. Please open it yourself"
                            if slot and slot.status == protocol.SLOT_CLOSED
                            else "The lobby could not be listed again")
                self._check_filling()
                return
            job.opened = False  # the last request may be lost
            self._send("SendGameLobbySetup", {})

    def _relist_step(self) -> None:
        """Go on with a roster that has just arrived."""
        job = self._relist
        if job is None or not self.managing:
            return
        now = self.clock()
        if job.slot is None:
            spare = self.lobby.spare_slot
            if not self._may_relist(now) or not spare:
                self._relist = None
                return
            job.slot, job.sent = spare.index, now
            self.slot_command("CloseSlot", job.slot)
            return
        slot = next((s for s in self.lobby.slots if s.index == job.slot), None)
        if slot and slot.status == protocol.SLOT_CLOSED:
            job.closed = True
            if not job.opened:
                job.opened, job.sent = True, now
                self.slot_command("OpenSlot", job.slot)
        elif job.closed or slot is None or slot.status == protocol.SLOT_TAKEN:
            self._relist, self._quiet_since = None, now
            if job.closed and not self._relisted:
                self._relisted = True  # told once per lobby
                self.on_log("Nobody joined for a while, so the lobby was listed again")

    def _check_filling(self) -> None:
        if self._slot_held:
            return
        lobby = self.lobby
        if lobby.open_slots:
            self._told_full = False
            if lobby.open_slots == 1 and lobby.capacity > 2 and not self._told_nearly:
                self._told_nearly = True
                self.on_milestone("nearly")
        elif len(lobby.players) > 1 and not self._told_full:
            self._told_full = True
            self.on_alert("Lobby full", "The game starts soon." if self.auto_start
                          else "Start the game when you are ready.")

    def _check_entry(self, slot: Slot) -> None:
        if slot.is_self or slot.key in self._kicks:
            return
        ban = self.store.ban_for(slot.name)
        if ban:
            self.kick(slot.name, ban["reason"] or "banned", ban=True)
            return
        p = self.profile
        if self.ratings and (p.min_elo or p.min_games) and not self.store.is_admin(slot.name):
            r = self.store.rating(slot.name, self.group)
            if r.elo < p.min_elo:
                self.kick(slot.name, f"rating {r.elo:.0f} is below {p.min_elo}")
            elif r.games < p.min_games:
                self.kick(slot.name, f"{r.games} of {p.min_games} required games")

    def _send_kicks(self, fresh: bool = False) -> None:
        now = self.clock()
        for key, kick in list(self._kicks.items()):
            slot = self.lobby.by_name(kick.name)
            if slot is None or slot.is_self:
                del self._kicks[key]
            elif (fresh and not kick.attempts) or now - kick.sent >= RETRY_KICK:
                if kick.attempts >= KICK_ATTEMPTS:
                    self.on_log(f"Could not remove {kick.name}")
                    del self._kicks[key]
                    continue
                kick.sent, kick.attempts = now, kick.attempts + 1
                self._send("BanPlayerFromGameLobby" if kick.ban else "KickPlayerFromGameLobby",
                           {"slot": slot.index})

    def _on_leave(self, _payload: dict) -> None:
        if self.phase is Phase.STARTING:
            self._left = True  # also sent while loading; the next screen decides
        elif self.phase is Phase.LOBBY:
            self._lobby_lost()

    def _lobby_lost(self) -> None:
        self.on_log("Lobby closed")
        self._finished_name = self.lobby.name if self.lobby else None
        self._after_lobby()

    def _after_lobby(self) -> None:
        # Somebody else's game does not use up a hosting session without rehost.
        mine = self.lobby is not None and self.lobby.is_host
        self.lobby = None
        self._reset_lobby_state()
        if self.hosting and (self.profile.rehost or not mine):
            self.until = self.clock() + self.profile.rehost_delay
            self._set(Phase.COOLDOWN)
        else:
            self.hosting = False
            self._set(Phase.IDLE)

    # Chat ----------------------------------------------------------------
    def _send_chat(self, text: str) -> None:
        self._echo.append(text)
        self._send("SendGameChatMessage", {"content": text})

    def _on_chat_message(self, payload: dict) -> None:
        message = payload.get("message")
        if not isinstance(message, dict) or message.get("source") != "gameChat" or not self.lobby:
            return
        sender = str(message.get("sender") or "")
        text = str(message.get("content") or "").strip()
        slot = self._sender(sender)
        self.on_chat(slot.name if slot else sender, text)
        if slot and slot.is_self and text in self._echo:
            self._echo.remove(text)
            return
        if slot:
            self.run_command(slot, text)

    def run_command(self, sender: Slot, text: str) -> None:
        # Also during the countdown, so that "stop" can still cancel it.
        if self.lobby and self.lobby.is_host and self.phase in (Phase.LOBBY, Phase.STARTING):
            reply = commands.execute(self, sender, text)
            if reply:
                self.say(reply)

    def type_line(self, text: str) -> None:
        """A line typed by the host in the tool: a command or plain chat."""
        if not self.lobby:
            return
        prefix = self.config.settings.command_prefix
        if prefix and text.startswith(prefix) and self.lobby.me:
            self.run_command(self.lobby.me, text)
        else:
            self.say(text)

    def _sender(self, name: str) -> Slot | None:
        """The slot that wrote a message; None when two players share a short name."""
        exact = self.lobby.by_name(name)
        if exact or "#" in name:
            return exact
        same = [s for s in self.lobby.humans
                if protocol.short_name(s.name).casefold() == name.casefold()]
        return same[0] if len(same) == 1 else None

    def _greet(self, now: float) -> None:
        for key in [k for k, at in self._welcome.items() if at <= now]:
            del self._welcome[key]
            slot = next((s for s in self.lobby.humans if s.key == key), None)
            if slot and self.profile.welcome and key not in self._kicks:
                self.say(self._fill(self.profile.welcome, slot.name))

    def _fill(self, template: str, name: str = "") -> str:
        rating = self.store.rating(name, self.group)
        for token, value in {
            "{elo}": f"{rating.elo:.0f}" if self.ratings else "-",
            "{games}": str(rating.games if self.ratings else self.store.history(name).games),
            "{players}": str(len(self.lobby.players)), "{slots}": str(self.lobby.capacity),
            "{map}": self.lobby.map_name, "{name}": protocol.short_name(name),
        }.items():
            template = template.replace(token, value)
        return template

    # Starting ------------------------------------------------------------
    def _ready(self) -> bool:
        if self._kicks or not self.lobby.players:
            return False
        if self.auto_start == "full":
            return self.lobby.open_slots == 0
        return len(self.lobby.players) >= int(self.auto_start)

    def _start(self, auto: bool) -> None:
        self._auto_started = auto
        self._begin_starting()
        self._send("LobbyStart", {})
        if auto:
            self.on_alert("Game starting", protocol.plain(self.lobby.name))

    def _begin_starting(self) -> None:
        self._balancing, self.start_at = None, None
        self._locked = self._left = False
        self._start_players = {s.key for s in self.lobby.players}
        self._set(Phase.STARTING)

    def _on_countdown(self, payload: dict) -> None:
        details = payload.get("details") or {}
        if details.get("countdownActive"):
            if self.phase is Phase.LOBBY:  # started from the game's own button
                self._auto_started = False
                self._begin_starting()
            self._locked |= bool(details.get("countdownLocked"))
        elif self.phase is Phase.STARTING and not self._locked:
            self._start_cancelled("Start cancelled")

    def _start_cancelled(self, why: str) -> None:
        self.on_log(why)
        self._set(Phase.LOBBY)
        self._hold_until = self.clock() + HOLD_AFTER_CANCEL
        self._send("SendGameLobbySetup", {})

    def _auto(self, now: float) -> None:
        if self._balancing or self._slot_held or now < self._hold_until:
            return
        if not self.auto_start:  # balance a full lobby once, the host starts it
            names = {p.key for p in self.lobby.players}
            if self.auto_balance and not self.lobby.open_slots and names != self._balanced_for:
                self._balanced_for = names
                self.balance_now()
            return
        if not self._ready():
            if self.start_at is not None:
                self.start_at = None
                self.say("Start cancelled, waiting for players.")
        elif self.start_at is None:
            delay = max(self.profile.start_delay, GAME_COUNTDOWN)
            self.start_at = now + delay - GAME_COUNTDOWN  # the game counts the rest
            self.say(f"Starting in {delay} seconds.")
        elif now >= self.start_at:
            self.start_at = None
            if not (self.auto_balance and self.balance_now(then_start=True)):
                self._start(auto=True)

    def _balance_step(self) -> None:
        job, now = self._balancing, self.clock()
        if not job or not self.managing:
            return
        if set(job.target) != {p.name for p in self.lobby.players}:
            self._balancing = None
            self.on_log("Balance stopped: the players changed")
            return
        step = balance.next_step(self.lobby, job.target)
        if step is None:
            self._balancing = None
            self.say("Teams balanced. " + self.team_summary())
            self._after_balance(job)
            return
        if step == job.step:
            if now - job.sent < STEP_TIMEOUT:
                return
            job.attempts += 1
        else:
            job.step, job.attempts = step, 1
        if job.attempts > STEP_ATTEMPTS or now > job.deadline:
            self._balancing = None
            self.on_log("Balance failed: the map or lobby settings do not allow the move")
            self._after_balance(job)
            return
        job.sent = now
        if step[0] == "swap":
            self.swap(step[1], step[2])
        else:
            self._send("SetTeam", {"slot": self.lobby.by_name(step[1]).index, "team": step[2]})
        self._send("SendGameLobbySetup", {})

    def _after_balance(self, job: Balancing) -> None:
        if job.then_start and self.auto_start and self._ready():
            self._start(auto=True)

    def team_summary(self) -> str:
        group, parts = self.group, []
        for team, members in self._teams().items():
            mean = sum(self.store.rating(p, group).elo for p in members) / len(members)
            parts.append(f"{self.lobby.team_label(team)}: {mean:.0f}")
        return " | ".join(parts)

    def _teams(self) -> dict[int, list[str]]:
        teams: dict[int, list[str]] = {}
        for p in self.lobby.players:
            if p.name:
                teams.setdefault(p.team, []).append(p.name)
        return dict(sorted(teams.items()))

    # Game ----------------------------------------------------------------
    def _game_started(self) -> None:
        if self.phase in (Phase.INGAME, Phase.OFFLINE):
            return
        self._game_id, self._game_left, self._report_proven = None, False, False
        self._game_began = self.clock()
        if self.lobby and self.phase in (Phase.LOBBY, Phase.STARTING):
            teams = self._teams()
            if len(teams) > 1:
                path = self.lobby.map_path.replace("\\", "/").rsplit("/", 1)[-1]
                self._game_id = self.store.start_game(
                    self.lobby.name, self.lobby.map_name or path, self.group, teams,
                    {t: self.lobby.team_label(t) for t in teams},
                    self._group_of(self.lobby.map_path))
            self.on_log(f"Game started with {len(self.lobby.players)} players")
            me = self.lobby.me
            if (self.hosting and self.lobby.is_host and self.profile.leave_on_load
                    and me and me.is_observer):
                self._game_left = True
                self._send("LeaveGame", {})
        self._balancing, self.start_at = None, None
        self._set(Phase.INGAME)
        self.on_games()

    def _game_over(self) -> None:
        """Called for every sign that a game ended; only the first one counts."""
        if self.phase is not Phase.INGAME:
            return
        self._resume_game = False
        seconds = self.clock() - self._game_began
        if self._game_id is not None:
            short = not self._game_left and seconds < self.config.settings.min_game_minutes * 60
            self.store.end_game(self._game_id, None if self._game_left else seconds, short)
            self._score_until = self.clock() + SCORE_WINDOW
            if not self._game_left:
                self.on_game_over(self._game_id)
            if self._report_proven:
                self._apply_suggestion()
        self.on_log("Left the game, it continues without you" if self._game_left
                    else f"Game over after {seconds / 60:.0f} min")
        if self.lobby:
            self._finished_name = self.lobby.name
            self._map_index += self.lobby.is_host
        self._after_lobby()
        self.on_games()

    def _on_score(self, payload: dict) -> None:
        """The results screen says whether we won, which names the winner in many maps."""
        if self._game_id is None or not (
                self.phase is Phase.INGAME or self.clock() < self._score_until):
            return
        won = (payload.get("scoreInfo") or {}).get("localPlayerWon")
        game = self.store.game(self._game_id)
        if not isinstance(won, bool) or game is None:
            return
        me = self.self_name.casefold()
        mine = next((t for t, members in game.teams.items()
                     if me in (m.casefold() for m in members)), None)
        others = [t for t in game.teams if t != mine]
        if mine is None or (not won and len(others) != 1):
            return
        winner = mine if won else others[0]
        plausible, proven = self.store.report(self._game_id, winner)
        if game.status != "rated":
            self.store.suggest(self._game_id, winner if plausible else None)
            self._report_proven = proven
            if proven:
                self._apply_suggestion()
        self.on_games()

    def replay_read(self, game_id: int, replay: Replay, fresh: bool = True) -> None:
        """Add what the replay knows: statistics, who left early, on some maps who won.

        `fresh` is False for an old game: no questions and no messages about that.
        """
        game = self.store.game(game_id)
        if game is None:
            return
        self.store.set_details(game_id, replay.mode, replay.stats,
                               self._with_mode(game.base, replay.mode))
        early = [leave for leave in replay.early_leavers() if leave.name.casefold() != self.self_name.casefold()]
        for leave in early:
            self.store.mark_early(game_id, leave.name)
            if fresh:
                self.on_log(f"{leave.name} left early, at {clock_text(leave.at)} "
                            f"of {clock_text(replay.length)}")
        ask = [leave for leave in early if not self.store.ban_for(leave.name)]
        if ask and fresh:
            self.on_early_leavers(ask, replay.length)
        won = {n.casefold() for n in replay.winners()}
        sides = [t for t, members in game.teams.items()
                 if won & {m.casefold() for m in members}]
        if len(sides) == 1 and game.status == "pending":
            plausible, proven = self.store.report(game_id, sides[0])
            self.store.suggest(game_id, sides[0] if plausible else None)
            if fresh and proven:
                self._apply_suggestion(game_id)
        elif game.status == "pending" and game.suggested is None:
            learned = self.store.learned_winner(game_id)
            if learned:  # only a likely winner, so never applied without asking
                self.store.suggest(game_id, learned[0])
                if fresh:
                    self.on_log(f"{game.labels.get(learned[0])} probably won, going by “{learned[1]}”")
        self.on_games()

    def _apply_suggestion(self, game_id: int | None = None) -> None:
        gid = game_id if game_id is not None else self._game_id
        if gid is None:
            return
        game = self.store.game(gid)
        if (game is not None and self.config.settings.auto_apply_results
                and game.status == "pending" and game.suggested is not None):
            self.on_log(f"Result recorded: {game.labels.get(game.suggested)} won")
            self.set_winner(game.id, game.suggested)

    # Clock ---------------------------------------------------------------
    def tick(self) -> None:
        now = self.clock()
        if self.phase is Phase.WAITING:
            if self.lobby:
                return
            if now >= self._next_probe:
                self._probe()
            if now - self._since >= TRY_ANYWAY:
                # Not every client state answers the questions above. A wrong guess only
                # costs a refused request, and those are limited.
                self._create()
        elif self.phase is Phase.CREATING:
            if now - self._since > CREATE_TIMEOUT:
                self._create_failed("No answer to the lobby request")
        elif self.phase is Phase.COOLDOWN:
            if now >= self.until:
                self._send("ScoreScreenClose", {})
                self._send("InitializeNetProvider", {})
                self._wait_for_menu()
        elif self.phase is Phase.STARTING:
            self._flush_chat(now)
            if now - self._since > START_TIMEOUT:
                if self._left:
                    self._lobby_lost()
                else:
                    self._start_cancelled("The game did not start")
        elif self.phase is Phase.LOBBY:
            if self.managing:
                self._tick_host(now)
            if self.phase is Phase.LOBBY:
                self._flush_chat(now)

    def _tick_host(self, now: float) -> None:
        self._take_seat(now)
        self._greet(now)
        p = self.profile
        if p.announcement and now >= self._next_announcement:
            self._next_announcement = now + max(1, p.announcement_minutes) * 60
            if len(self.lobby.humans) > 1:
                self.say(self._fill(p.announcement))
        self._send_kicks(fresh=False)
        self._balance_step()
        self._tick_relist(now)
        if self.phase is Phase.LOBBY:
            self._auto(now)

    def _take_seat(self, now: float) -> None:
        """Move the host to an observer slot when the profile asks for it."""
        me = self.lobby.me
        if (self.hosting and self.profile.host_seat == "observe" and me and not me.is_observer
                and self._observe_tries < 3 and now >= self._observe_at):
            self._observe_tries += 1
            self._observe_at = now + 3
            self._send("SetTeam", {"slot": me.index, "team": protocol.OBSERVER_TEAM})
            self._send("SendGameLobbySetup", {})

    def _flush_chat(self, now: float) -> None:
        if self._chat and now >= self._next_chat:
            self._next_chat = now + CHAT_GAP
            self._send_chat(self._chat.popleft())
