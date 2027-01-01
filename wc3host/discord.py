"""Optional messages to a Discord channel through a webhook the host created."""
from __future__ import annotations

import json
import re
from typing import Callable

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from . import __version__
from .protocol import Lobby, plain

_WEBHOOK = re.compile(r"https://(?:canary\.|ptb\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+")


def valid(url: str) -> bool:
    return bool(_WEBHOOK.fullmatch(url))


def lobby_message(kind: str, lobby: Lobby) -> str:
    count = f"{len(lobby.players)}/{lobby.capacity}"
    name, map_name = plain(lobby.name), lobby.map_name
    if kind == "nearly":
        return f"One slot left in **{name}** ({count}, {map_name})"
    return f"Lobby open: **{name}** ({count}, {map_name})"


class Discord(QObject):
    test_result = Signal(bool, str)

    def __init__(self, log: Callable[[str], None], parent: QObject | None = None):
        super().__init__(parent)
        self._log = log
        self._network = QNetworkAccessManager(self)
        self._network.finished.connect(self._done)

    def send(self, url: str, text: str, test: bool = False) -> bool:
        if not valid(url):
            if test:
                self.test_result.emit(False, "That is not a Discord webhook address.")
            return False
        request = QNetworkRequest(QUrl(url))
        request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        request.setRawHeader(b"User-Agent", f"WC3HostTool/{__version__}".encode())
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
        request.setTransferTimeout(10_000)
        # A lobby name must not be able to ping anybody.
        body = {"content": text[:1900], "allowed_mentions": {"parse": []}}
        reply = self._network.post(request, json.dumps(body).encode())
        if test:
            reply.setProperty("is_test", True)
        return True

    def _done(self, reply: QNetworkReply) -> None:
        is_test = bool(reply.property("is_test"))
        if reply.error() != QNetworkReply.NetworkError.NoError:
            # errorString() would contain the secret address
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            msg = f"Discord did not accept the message ({status or 'no connection'})"
            self._log(msg)
            if is_test:
                self.test_result.emit(False, msg)
        elif is_test:
            self.test_result.emit(True, "Test message sent to Discord.")
        reply.deleteLater()
