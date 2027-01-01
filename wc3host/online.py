"""The public list of open lobbies, used to notice newer versions of the host's maps."""
from __future__ import annotations

import json

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from . import __version__

URL = "https://api.wc3stats.com/gamelist"
MAX_SIZE = 5_000_000


def map_names(raw: bytes) -> list[str]:
    """Map file names in the answer. Raises ValueError when it is something else."""
    data = json.loads(raw)
    games = data.get("body") if isinstance(data, dict) else None
    if not isinstance(games, list):
        raise ValueError("unexpected answer")
    found = {g["map"] for g in games if isinstance(g, dict) and isinstance(g.get("map"), str)}
    return sorted(n for n in found if len(n) < 200 and n.casefold().endswith((".w3x", ".w3m")))


class OpenLobbies(QObject):
    """Only downloads the list. Nothing about the host or their maps is sent."""
    found = Signal(list)
    failed = Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._network = QNetworkAccessManager(self)
        self._network.finished.connect(self._done)
        self._busy = False

    def check(self) -> None:
        if self._busy:
            return
        self._busy = True
        request = QNetworkRequest(QUrl(URL))
        request.setRawHeader(b"User-Agent", f"WC3HostTool/{__version__}".encode())
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
        request.setTransferTimeout(20_000)
        reply = self._network.get(request)
        reply.downloadProgress.connect(lambda got, _all: got > MAX_SIZE and reply.abort())

    def _done(self, reply: QNetworkReply) -> None:
        self._busy = False
        reply.deleteLater()
        try:
            if reply.error() != QNetworkReply.NetworkError.NoError:
                raise ValueError("no answer")
            names = map_names(bytes(reply.readAll()))
        except ValueError:
            self.failed.emit()
        else:
            self.found.emit(names)
