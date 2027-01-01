"""A log of the exchange with the game, started anew each session."""
from __future__ import annotations

import json
from pathlib import Path
from time import strftime

# Messages needed to follow hosting. Of all others only the name is written.
DETAILED = {"SetGlueScreen", "MultiplayerGameCreateStarted", "MultiplayerGameCreateResult",
            "MultiplayerGameLeave", "LobbyCountdown", "OnNetProviderChanged",
            "OnNetProviderInitialized", "LoggedOut", "GameClosed", "GameVersion",
            "ScreenTransitionInfo", "SetOverlayScreen", "GameLobbySetup"}
MAX_BYTES = 2_000_000


class Trace:
    def __init__(self, path: Path):
        self._size, self._repeat = 0, ""
        self._file = None
        try:
            if path.is_file() and path.stat().st_size > 0:
                path.replace(path.with_name(path.stem + ".prev" + path.suffix))
        except OSError:
            pass
        try:
            self._file = open(path, "w", encoding="utf-8")
        except OSError:
            self._file = None  # diagnostics must never stop the tool

    def note(self, text: str) -> None:
        if self._file and self._size < MAX_BYTES:
            line = f"{strftime('%H:%M:%S')} {text}\n"
            try:
                self._size += len(line.encode("utf-8"))
                self._file.write(line)
                self._file.flush()
            except OSError:
                try:
                    self._file.close()
                except OSError:
                    pass
                self._file = None

    def sent(self, message: str, payload: dict) -> None:
        if message == "SendGameChatMessage":
            payload = {}
        elif payload.get("password"):
            payload = {**payload, "password": "***"}
        self._repeat = ""
        self.note(f"> {message} {json.dumps(payload, ensure_ascii=False)}")

    def received(self, message: dict) -> None:
        kind, payload = str(message.get("messageType")), message.get("payload")
        detail = ""
        if kind == "GameLobbySetup" and isinstance(payload, dict):
            # The essentials first: long rosters are cut off.
            first = {k: payload.get(k) for k in ("isHost", "maxTeams", "teamData")}
            detail = json.dumps({**first, **payload}, ensure_ascii=False)[:6000]
        elif kind == "UpdateScoreInfo" and isinstance(payload, dict):
            score = payload.get("scoreInfo")
            won = score.get("localPlayerWon") if isinstance(score, dict) else None
            detail = f"localPlayerWon {won if isinstance(won, bool) else None}"
        elif kind in DETAILED:
            detail = json.dumps(payload, ensure_ascii=False)[:3000]
        elif kind == "GameList" and isinstance(payload, dict):
            games = payload.get("games") or []
            regions = sorted({str(g.get("region")) for g in games if isinstance(g, dict)})
            detail = f"{len(games)} games, regions {regions}"
        elif kind == self._repeat:
            return
        self._repeat = kind
        self.note(f"< {kind} {detail}")

    def close(self) -> None:
        if self._file:
            self._file.close()
