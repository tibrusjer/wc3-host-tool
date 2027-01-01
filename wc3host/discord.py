"""Optional messages to a Discord channel through a webhook the host created."""
from __future__ import annotations

import json
import re
from typing import Callable

from PySide6.QtCore import QObject, QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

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
    def __init__(self, log: Callable[[str], None], parent: QObject | None = None):
        super().__init__(parent)
        self._log = log
        self._network = QNetworkAccessManager(self)
        self._network.finished.connect(self._done)

    def send(self, url: str, text: str) -> bool:
        if not valid(url):
            return False
        request = QNetworkRequest(QUrl(url))
        request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        request.setTransferTimeout(10_000)
        # A lobby name must not be able to ping anybody.
        body = {"content": text[:1900], "allowed_mentions": {"parse": []}}
        self._network.post(request, json.dumps(body).encode())
        return True

    def _done(self, reply: QNetworkReply) -> None:
        if reply.error() != QNetworkReply.NetworkError.NoError:
            # errorString() would contain the secret address
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            self._log(f"Discord did not accept the message ({status or 'no connection'})")
        reply.deleteLater()
