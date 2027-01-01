"""A stand-in for Warcraft III, for tests and `--demo`. It speaks the same websocket."""
from __future__ import annotations

import json
import random

from PySide6.QtCore import QObject, QTimer, QUrl
from PySide6.QtNetwork import QHostAddress, QNetworkRequest
from PySide6.QtWebSockets import QWebSocket, QWebSocketServer

SELF = "DemoHost#1000"
NAMES = ["Arthas#2101", "Jaina#2102", "Thrall#2103", "Cairne#2104", "Illidan#2105",
         "Maiev#2106", "Rexxar#2107", "Uther#2108", "Kael#2109", "Vashj#2110"]


class FakeGame(QObject):
    """Two teams of `team_size`. With `interval` ms players join by themselves."""

    def __init__(self, tool_port: int, team_size: int = 4, interval: int = 0,
                 game_ms: int = 300, parent: QObject | None = None):
        super().__init__(parent)
        self.team_size, self.game_ms = team_size, game_ms
        self.received: list[tuple[str, dict]] = []
        self.lobby: dict | None = None
        self.counting = False
        self.won = True
        self._clients: list[QWebSocket] = []
        self._server = QWebSocketServer("game", QWebSocketServer.SslMode.NonSecureMode, self)
        self._server.newConnection.connect(self._accept)
        self._server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost), 0)
        host = f"127.0.0.1:{self._server.serverPort()}"

        # What the script inside the game's page does.
        self._page = QWebSocket(f"http://{host}")
        self._page.setParent(self)
        self._page.connected.connect(lambda: self._page.sendTextMessage(json.dumps(
            {"type": "hello", "url": f"ws://{host}/webui-socket/1234567890123"})))
        self._page.open(QNetworkRequest(QUrl(f"ws://127.0.0.1:{tool_port}")))

        self._joiner = QTimer(self, interval=interval or 1000)
        self._joiner.timeout.connect(self._someone_joins)
        if interval:
            self._joiner.start()

    # Transport
    def _accept(self) -> None:
        client = self._server.nextPendingConnection()
        self._clients.append(client)
        client.textMessageReceived.connect(self._on_text)
        self.emit("UpdateUserInfo", {"user": {"battleTag": SELF, "userRegion": "eu"}})

    def emit(self, kind: str, payload: dict) -> None:
        text = json.dumps({"messageType": kind, "payload": payload})
        for client in self._clients:
            client.sendTextMessage(text)

    def _on_text(self, text: str) -> None:
        data = json.loads(text)
        name, payload = data["message"], data["payload"]
        self.received.append((name, payload))
        handler = getattr(self, "_do_" + name, None)
        if handler:
            handler(payload)

    def sent(self, name: str) -> list[dict]:
        return [p for n, p in self.received if n == name]

    # Roster
    def _slot(self, index: int) -> dict:
        return {"slot": index, "slotStatus": 0, "slotType": 0, "team": index // self.team_size,
                "name": "", "id": 255, "isSelf": False, "isObserver": False,
                "playerRegion": "", "color": index, "race": 0, "handicap": 100}

    def _seat(self, slot: dict, name: str) -> None:
        slot.update(slotStatus=2, slotType=0, name=name, id=slot["slot"] + 1,
                    isSelf=name == SELF, playerRegion="eu")

    def roster(self) -> None:
        if self.lobby:
            self.emit("GameLobbySetup", self.lobby)

    def join(self, name: str) -> None:
        slot = next((p for p in self.lobby["players"] if p["slotStatus"] == 0), None)
        if slot:
            self._seat(slot, name)
            self.roster()

    def leave(self, name: str) -> None:
        for slot in self.lobby["players"]:
            if slot["name"] == name:
                self._empty(slot)
        self.roster()

    def _empty(self, slot: dict) -> None:
        slot.update(slotStatus=0, slotType=0, name="", id=255, isSelf=False, playerRegion="")

    def _someone_joins(self) -> None:
        if self.lobby and not self.counting:
            here = {p["name"] for p in self.lobby["players"]}
            free = [n for n in NAMES if n not in here]
            if free:
                self.join(random.choice(free))

    def chat(self, sender: str, text: str) -> None:
        self.emit("ChatMessage", {"message": {"source": "gameChat", "sender": sender,
                                              "content": text, "type": "message"}})

    # Commands
    def _do_SendGameLobbySetup(self, _p):
        self.roster()

    def _do_GetGameList(self, _p):
        self.emit("GameList", {"games": [] if self.lobby else
                               [{"id": 7, "region": "eu", "name": "x", "maxPlayers": 8}]})

    def _do_CreateLobby(self, p):
        self.lobby = {
            "isHost": True, "lobbyName": p["gameName"],
            "mapData": {"mapPath": p["filename"], "mapName": p["filename"].rsplit("/", 1)[-1]},
            "teamData": {"teams": [{"team": 0, "name": "West"}, {"team": 1, "name": "East"}]},
            "players": [self._slot(i) for i in range(self.team_size * 2)]}
        self._seat(self.lobby["players"][0], SELF)
        self.emit("MultiplayerGameCreateStarted", {})
        self.emit("MultiplayerGameCreateResult", {"details": {"success": True}})
        self.emit("SetGlueScreen", {"screen": "GAME_LOBBY"})

    def _do_SendGameChatMessage(self, p):
        self.chat(SELF, p["content"])
        words = p["content"].split()
        if len(words) == 3 and words[0] == "!swap" and self.lobby:
            pair = [next((s for s in self.lobby["players"] if s["name"] == w), None)
                    for w in words[1:]]
            if all(pair):
                self._exchange(*pair)

    def _exchange(self, a: dict, b: dict) -> None:
        for field in ("slotStatus", "slotType", "name", "id", "isSelf", "playerRegion"):
            a[field], b[field] = b[field], a[field]
        self.roster()

    def _do_SetTeam(self, p):
        slot = self.lobby["players"][p["slot"]]
        goal = next((s for s in self.lobby["players"]
                     if s["team"] == p["team"] and s["slotStatus"] == 0), None)
        if goal:
            self._exchange(slot, goal)

    def _do_OpenSlot(self, p):
        self._empty(self.lobby["players"][p["slot"]])

    def _do_CloseSlot(self, p):
        self._empty(self.lobby["players"][p["slot"]])
        self.lobby["players"][p["slot"]]["slotStatus"] = 1

    def _do_SetComputerSlot(self, p):
        self.lobby["players"][p["slot"]].update(slotStatus=2, slotType=1, name="Computer (Normal)")

    def _do_KickPlayerFromGameLobby(self, p):
        self._empty(self.lobby["players"][p["slot"]])
        self.roster()

    _do_BanPlayerFromGameLobby = _do_KickPlayerFromGameLobby

    def _do_LobbyStart(self, _p):
        self.counting = True
        self.emit("LobbyCountdown", {"details": {"countdownActive": True}})
        QTimer.singleShot(200, self._load)

    def _do_LobbyCancel(self, _p):
        if self.counting:
            self.counting = False
            self.emit("LobbyCountdown", {"details": {"countdownActive": False}})

    def _load(self) -> None:
        if self.counting:
            self.emit("LobbyCountdown", {"details": {"countdownActive": True, "countdownLocked": True}})
            self.emit("SetGlueScreen", {"screen": "LOADING_SCREEN"})
            self.emit("LobbyCountdown", {"details": {"countdownActive": False}})
            QTimer.singleShot(self.game_ms, self._finish)

    def _finish(self) -> None:
        self.counting = False
        self.emit("GameClosed", {})
        self.emit("SetGlueScreen", {"screen": "SCORE_SCREEN"})
        self.emit("UpdateScoreInfo", {"scoreInfo": {"localPlayerWon": self.won}})
        self.roster()  # the real client also repeats the old roster
        self.lobby = None

    def _do_LeaveGame(self, _p):
        self.lobby, self.counting = None, False
        self.emit("MultiplayerGameLeave", {})
        self.emit("SetGlueScreen", {"screen": "MAIN_MENU"})
