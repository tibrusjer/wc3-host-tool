"""Connects to the game's websocket once the in-game script has reported its address."""
from __future__ import annotations

import json
import re

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QHostAddress, QNetworkProxy
from PySide6.QtWebSockets import QWebSocket, QWebSocketServer

from .webui import PORT

_GAME_URL = re.compile(r"ws://(?:127\.0\.0\.1|localhost):(\d{1,5})/webui-socket/[0-9A-Za-z-]{5,64}")
_ORIGIN = re.compile(r"http://(?:127\.0\.0\.1|localhost)(?::\d{1,5})?")
MAX_PAGES = 8


class Bridge(QObject):
    connected = Signal()
    disconnected = Signal()
    message = Signal(dict)
    problem = Signal(str)

    def __init__(self, port: int = PORT, parent: QObject | None = None):
        super().__init__(parent)
        self._pages: list[QWebSocket] = []
        self._owner: QWebSocket | None = None
        self._waiting: dict[QWebSocket, str] = {}  # addresses from pages that are not the owner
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
        if len(self._pages) >= MAX_PAGES:
            page.close()
            page.deleteLater()
            return
        self._pages.append(page)
        page.textMessageReceived.connect(lambda text, p=page: self._hello(p, text))
        page.disconnected.connect(lambda p=page: self._page_closed(p))

    def _page_closed(self, page: QWebSocket) -> None:
        self._waiting.pop(page, None)
        if page in self._pages:
            self._pages.remove(page)
            page.deleteLater()
        if page is self._owner:
            self._owner = None
            if self._waiting:  # a reloaded page can report before the old one is gone
                self._take(*next(reversed(self._waiting.items())))

    def _hello(self, page: QWebSocket, text: str) -> None:
        try:
            url = json.loads(text).get("url", "")
        except (ValueError, AttributeError):
            return
        match = _GAME_URL.fullmatch(url) if isinstance(url, str) else None
        if not match or not 1 <= int(match[1]) <= 65535:
            self.problem.emit("The game sent an address this version does not understand")
            return
        # Do not let another local page hijack or drop a live game session.
        if self._live and self._owner is not None and page is not self._owner:
            self._waiting.pop(page, None)
            self._waiting[page] = url  # pages report only once, so keep it for later
            return
        self._take(page, url)

    def _take(self, page: QWebSocket, url: str) -> None:
        self._waiting.pop(page, None)
        self._owner = page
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
        self._waiting.clear()
        self._owner = None
        self._server.close()
