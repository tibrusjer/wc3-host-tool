"""Looks on GitHub for a newer version of this tool. It never downloads or installs anything."""
from __future__ import annotations

import json
import re

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from . import __version__

REPOSITORY = "tibrusjer/wc3-host-tool"
LATEST = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
DOWNLOAD = f"https://github.com/{REPOSITORY}/releases/latest"
MAX_SIZE = 1_000_000


def numbers(text: str) -> tuple[int, ...]:
    """'v1.2.0' -> (1, 2). Anything else is no version: ()."""
    found = re.fullmatch(r"v?(\d{1,6}(?:\.\d{1,6}){0,3})", text.strip())
    parts = [int(n) for n in found[1].split(".")] if found else []
    while parts and not parts[-1]:
        parts.pop()
    return tuple(parts)


def newer(raw: bytes, current: str = __version__) -> str | None:
    """The released version when it is newer. ValueError: not an answer about a release."""
    data = json.loads(raw)
    tag = data.get("tag_name") if isinstance(data, dict) else None
    if not isinstance(tag, str) or not numbers(tag):
        raise ValueError("unexpected answer")
    return tag.strip().removeprefix("v") if numbers(tag) > numbers(current) else None


class AppUpdates(QObject):
    available = Signal(str)
    current = Signal()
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
        request = QNetworkRequest(QUrl(LATEST))
        request.setRawHeader(b"User-Agent", f"WC3HostTool/{__version__}".encode())
        request.setRawHeader(b"Accept", b"application/vnd.github+json")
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
            version = newer(bytes(reply.readAll()))
        except ValueError:
            self.failed.emit()
            return
        if version:
            self.available.emit(version)
        else:
            self.current.emit()
