"""Connects to the game's websocket once the in-game script has reported its address."""
from __future__ import annotations

import json
import re

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QHostAddress, QNetworkProxy
from PySide6.QtWebSockets import QWebSocket, QWebSocketServer

from .webui import PORT

_GAME_URL = re.compile(r"ws://(?:127\.0\.0\.1|localhost):\d{1,5}/webui-socket/\d{5,24}")
_ORIGIN = re.compile(r"http://(?:127\.0\.0\.1|localhost)(?::\d{1,5})?")


class Bridge(QObject):
    connected = Signal()
    disconnected = Signal()
    message = Signal(dict)
    problem = Signal(str)

    def __init__(self, port: int = PORT, parent: QObject | None = None):
        super().__init__(parent)
        self._pages: list[QWebSocket] = []
        self._url = ""  # contains the session id: never log it
        self._live = False
        self._game: QWebSocket | None = None
        self._server = QWebSocketServer("wc3host", QWebSocketServer.SslMode.NonSecureMode, self)
        self._server.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        # Only the game's own local page may connect, not a website in a browser.
        self._server.originAuthenticationRequired.connect(
            lambda auth: auth.setAllowed(bool(_ORIGIN.fullmatch(auth.origin()))))
        self._server.newConnection.connect(self._accept)
        self.listening = self._server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost), port)
        self._retry = QTimer(self, interval=2000, singleShot=True)
        self._retry.timeout.connect(self._connect_game)

    @property
    def port(self) -> int:
        return self._server.serverPort()

    def _accept(self) -> None:
        page = self._server.nextPendingConnection()
        self._pages.append(page)
        page.textMessageReceived.connect(self._hello)
        page.disconnected.connect(lambda: self._page_closed(page))

    def _page_closed(self, page: QWebSocket) -> None:
        if page in self._pages:
            self._pages.remove(page)
            page.deleteLater()

    def _hello(self, text: str) -> None:
        try:
            url = json.loads(text).get("url", "")
        except (ValueError, AttributeError):
            return
        if not isinstance(url, str) or not _GAME_URL.fullmatch(url):
            self.problem.emit("The game sent an address this version does not understand")
            return
        if url != self._url or not self._live:
            self._url = url
            self._connect_game()

    def _connect_game(self) -> None:
        self._retry.stop()
        self._drop()
        game = QWebSocket()
        game.setParent(self)
        game.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        game.connected.connect(self._opened)
        game.disconnected.connect(self._closed)
        game.errorOccurred.connect(lambda _e: self._closed())
        game.textMessageReceived.connect(self._received)
        self._game = game
        game.open(QUrl(self._url))

    def _drop(self) -> None:
        """Forget the current game socket without reacting to its signals."""
        old, self._game = self._game, None
        if old is not None:
            old.blockSignals(True)
            old.abort()
            old.deleteLater()
        if self._live:
            self._live = False
            self.disconnected.emit()

    def _opened(self) -> None:
        self._live = True
        self.connected.emit()

    def _closed(self) -> None:
        if self._game is None:
            return
        self._drop()
        if self._pages:  # the game is still there, so its socket should come back
            self._retry.start()

    def _received(self, text: str) -> None:
        try:
            message = json.loads(text)
        except ValueError:
            return
        if isinstance(message, dict):
            self.message.emit(message)

    def send(self, message: str, payload: dict) -> None:
        if self._live and self._game:
            self._game.sendTextMessage(json.dumps(
                {"type": "webui", "message": message, "payload": payload}, ensure_ascii=False))

    def close(self) -> None:
        self._retry.stop()
        self._drop()
        for page in self._pages:
            page.blockSignals(True)
            page.close()
        self._pages.clear()
        self._server.close()
