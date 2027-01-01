"""Searches the maps on epicwar.com.

Only its search pages are read, when the host asks. The site does not want programs to use
its download links, so a map is downloaded by the host, on its page in the browser.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from html import unescape

from PySide6.QtCore import QObject, QUrl, QUrlQuery, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from . import __version__

SITE = "https://www.epicwar.com/maps/"
ORDERS = {"Newest": "time", "Most downloaded": "downloads", "Best rated": "rating"}
MAX_SIZE = 5_000_000
PER_PAGE = 20
_ENTRY = re.compile(r'<a class="float-left" href="/maps/(\d+)/">')


@dataclass(frozen=True)
class Found:
    number: int
    title: str
    author: str
    players: str
    file: str
    size: str
    date: str
    downloads: str

    @property
    def page(self) -> str:
        return f"{SITE}{self.number}/"


def parse(html: str) -> tuple[list[Found], bool]:
    """The maps on a search page and whether another page follows. ValueError: not such a page."""
    html = html.replace("<!-- -->", "")
    pieces = _ENTRY.split(html)
    if len(pieces) == 1 and "No maps found" not in html:
        raise ValueError("unexpected page")

    def pick(pattern: str, text: str) -> str:
        found = re.search(pattern, text, re.S)
        return unescape(found[1]).strip() if found else ""
    maps = []
    for number, text in zip(pieces[1::2], pieces[2::2]):
        title = pick(r'font-bold" href="/maps/\d+/">([^<]*)<', text)
        if title:
            maps.append(Found(
                int(number), title, pick(r'>by <span[^>]*>([^<]*)<', text),
                pick(r'title="(\d+) player', text), pick(r'/download/[^>]*>([^<]*)<', text),
                pick(r'/download/[^>]*>[^<]*</a>\s*\(([^)<]*)\)', text),
                pick(r'Date: </span>([^<]*)<', text), pick(r'Downloads: </span>([^<]*)<', text)))
    more = len(maps) >= PER_PAGE and bool(re.search(r'href="/maps/\?[^"]*page=', html))
    return maps, more


def address(words: str, order: str, page: int) -> QUrl:
    url, query = QUrl(SITE), QUrlQuery()
    query.addQueryItem("n", bytes(QUrl.toPercentEncoding(words)).decode())
    query.addQueryItem("sort", order)
    query.addQueryItem("order", "desc")
    if page > 1:
        query.addQueryItem("page", str(page))
    url.setQuery(query)
    return url


class Search(QObject):
    found = Signal(list, bool)
    failed = Signal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._network = QNetworkAccessManager(self)
        self._reply: QNetworkReply | None = None

    def start(self, words: str, order: str, page: int = 1) -> None:
        old, self._reply = self._reply, None
        if old is not None:
            old.abort()
        request = QNetworkRequest(address(words, order, page))
        request.setRawHeader(b"User-Agent", f"WC3HostTool/{__version__}".encode())
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
        request.setTransferTimeout(20_000)
        reply = self._reply = self._network.get(request)
        reply.downloadProgress.connect(lambda got, _all: got > MAX_SIZE and reply.abort())
        reply.finished.connect(lambda: self._done(reply))

    def _done(self, reply: QNetworkReply) -> None:
        reply.deleteLater()
        if reply is not self._reply:
            return  # replaced by a newer search
        self._reply = None
        try:
            if reply.error() != QNetworkReply.NetworkError.NoError:
                raise ValueError("no answer")
            maps, more = parse(bytes(reply.readAll()).decode("utf-8", "replace"))
        except ValueError:
            self.failed.emit()
        else:
            self.found.emit(maps, more)
