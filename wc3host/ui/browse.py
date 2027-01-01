from __future__ import annotations

from collections import deque
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from .. import downloads
from ..config import Config
from ..epicwar import ORDERS, Found, Search
from .widgets import Table, button, hint

OTHER_SITES = {"Hive Workshop": "https://www.hiveworkshop.com/repositories/maps.564/",
               "W3Reforged": "https://maps.w3reforged.com/maps"}
WATCH_LIMIT_SECONDS = 15 * 60


class BrowsePage(QWidget):
    """Search for maps online and add the ones downloaded in the browser."""
    added = Signal(str)  # path
    host = Signal(str)
    noticed = Signal(str)  # a map was downloaded

    def __init__(self, config: Config, folder: Path | None = None):
        super().__init__()
        self.config = config
        self._maps: list[Found] = []
        self._owned: set[str] = set()
        self._page = 1
        self._queue: deque[Path] = deque()
        self._ready: Path | None = None  # downloaded, waiting to be added
        self._new: str | None = None  # just added
        self._watch_until = 0.0
        self.open = self._open_url
        self.search = Search(self)
        self.search.found.connect(self._show)
        self.search.failed.connect(lambda: self._say("Epic War could not be searched. Try again later."))

        self.words = QLineEdit(placeholderText="Search maps on Epic War", clearButtonEnabled=True)
        self.words.returnPressed.connect(self._search)
        self.order = QComboBox()
        for label, value in ORDERS.items():
            self.order.addItem(label, value)
        self.order.activated.connect(lambda _i: self._search())
        top = QHBoxLayout()
        top.addWidget(self.words, 1)
        top.addWidget(self.order)
        top.addWidget(button("Search", self._search, primary=True))

        self.news = QFrame(objectName="banner")
        self.news_text = QLabel()
        self.news_text.setTextFormat(Qt.TextFormat.PlainText)
        self.add = button("Add to my maps", self._add, primary=True)
        self.use = button("Host this map", self._host, primary=True)
        row = QHBoxLayout(self.news)
        row.addWidget(self.news_text, 1)
        row.addWidget(self.add)
        row.addWidget(self.use)
        row.addWidget(button("Dismiss", self._dismiss))
        self.news.hide()

        self.table = Table(["Map", "Author", "Players", "Size", "Date", "Downloads", ""])
        for column, width in enumerate((340, 170, 70, 85, 100, 90)):
            self.table.setColumnWidth(column, width)
        self.table.itemSelectionChanged.connect(self._selected)
        self.table.itemDoubleClicked.connect(lambda _i: self._download())
        self.state = hint("")
        self.previous = button("Previous", lambda: self._go(self._page - 1))
        self.next = button("Next", lambda: self._go(self._page + 1))
        self.download = button("Download in browser", self._download, primary=True)
        bottom = QHBoxLayout()
        bottom.addWidget(self.download)
        for name, url in OTHER_SITES.items():
            bottom.addWidget(button(name, lambda url=url: self._visit(url),
                                    tip="Opens in your browser. Maps you download there can be added here."))
        bottom.addWidget(self.state, 1)
        bottom.addWidget(self.previous)
        bottom.addWidget(self.next)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.news)
        layout.addWidget(self.table, 1)
        layout.addWidget(hint("The map's page opens in your browser. Click the file there, and once it is "
                              "downloaded you can add it to your maps here."))
        layout.addLayout(bottom)

        place = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
        self.watcher = downloads.Watcher(folder or Path(place))
        self.timer = QTimer(self, interval=1500)
        self.timer.timeout.connect(self._look)
        self._show([], False)
        self._say("")

    def _open_url(self, url: str) -> None:
        QDesktopServices.openUrl(QUrl(url))

    def _say(self, text: str) -> None:
        self.state.setText(text)

    # Searching
    def look_for(self, words: str) -> None:
        self.words.setText(words)
        self._search()

    def _search(self) -> None:
        self._go(1)

    def _go(self, page: int) -> None:
        self._page = page
        self._say("Searching…")
        self.previous.setEnabled(False)
        self.next.setEnabled(False)
        self.search.start(self.words.text().strip(), self.order.currentData(), page)

    def _show(self, found: list, more: bool) -> None:
        self._maps = found
        self.previous.setEnabled(self._page > 1)
        self.next.setEnabled(more)
        self._fill()
        self._say(f"Page {self._page}" if found else "No maps found")

    def set_owned(self, names: set[str]) -> None:
        """File names in the maps folder, in lower case."""
        self._owned = names
        self._fill()

    def _fill(self) -> None:
        self.table.fill([(m.number, [m.title, m.author, m.players, m.size, m.date, m.downloads,
                                     "You have it" if m.file.casefold() in self._owned else ""])
                         for m in self._maps])
        self._selected()

    def _selected(self) -> None:
        self.download.setEnabled(self.table.selected() is not None)

    # Downloading
    def _download(self) -> None:
        found = next((m for m in self._maps if m.number == self.table.selected()), None)
        if found:
            self._visit(found.page)

    def get_from(self, url: str) -> None:
        self._say("Download the map in your browser. It shows up here when it is done.")
        self._visit(url)

    def _visit(self, url: str) -> None:
        self.watcher.start()  # first, so that a quick download is not missed
        self._watch_until = monotonic() + WATCH_LIMIT_SECONDS
        self.timer.start()
        self.open(url)

    def _look(self) -> None:
        found = self.watcher.look()
        if found:
            self._watch_until = monotonic() + WATCH_LIMIT_SECONDS
        for path in found:
            self._queue.append(path)
            self.noticed.emit(f"{path.name} is downloaded. Add it under Find maps")
        if self._ready is None and self._new is None and self._queue:
            self._next_ready()
        if not found and self._watch_until and monotonic() >= self._watch_until:
            self.timer.stop()

    def _next_ready(self, before: str = "") -> None:
        """Offer the next download. `before` is what happened to the previous one."""
        if self._queue:
            self._ready, self._new = self._queue.popleft(), None
            self._news(f"{before} {self._ready.name} is downloaded.".strip())

    def _news(self, text: str) -> None:
        self.news_text.setText(text)
        self.add.setVisible(self._ready is not None)
        self.use.setVisible(self._new is not None)
        self.news.show()

    def _add(self) -> None:
        path, self._ready = self._ready, None
        if path is None:
            return
        folder = self.config.settings.maps_dir
        if not folder or not Path(folder).is_dir():
            self._ready = path
            self._news("Set your Warcraft III maps folder in Settings first.")
            return
        try:
            new = downloads.add_all(path, Path(folder))
        except FileExistsError as error:
            self._news(f"{error}.")
        except OSError as error:
            self._news(f"{path.name} could not be added: {error.strerror or error}")
        else:
            self._new = str(new[0]) if len(new) == 1 else None  # of several, the host chooses
            self._news(f"{new[0].name} is in your maps folder." if self._new else
                       f"{len(new)} maps from {path.name} are in your maps folder.")
            self.added.emit(str(new[0]))
        if self._queue and self._new is None:
            text = self.news_text.text()
            self._next_ready(text if text.endswith(".") else text + ".")

    def _host(self) -> None:
        path = self._new
        self._dismiss()
        self.host.emit(path)

    def _dismiss(self) -> None:
        self._ready = self._new = None
        if self._queue:
            self._next_ready()
        else:
            self.news.hide()
