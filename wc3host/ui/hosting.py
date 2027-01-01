from __future__ import annotations

from dataclasses import replace
from html import escape
from pathlib import Path

from PySide6.QtCore import QRect, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMenu, QMessageBox, QPushButton, QScrollArea, QSpinBox, QStyledItemDelegate,
                               QVBoxLayout, QWidget)

from .. import mapinfo, maps, protocol
from ..config import Config, Profile, expand_lobby_name, numbered
from .widgets import button, hint, no_wheel


STAR = Qt.ItemDataRole.UserRole + 1
STAR_WIDTH = 28


class Scanner(QThread):
    done = Signal(list)

    def __init__(self, folder: str, parent):
        super().__init__(parent)
        self.folder = folder

    def run(self) -> None:
        self.done.emit(maps.scan(Path(self.folder)))


class _Stars(QStyledItemDelegate):
    """Draws a star at the right end of each row."""

    def paint(self, painter, option, index) -> None:
        on = bool(index.data(STAR))
        area = QRect(option.rect)
        option.rect.setRight(area.right() - STAR_WIDTH)
        super().paint(painter, option, index)
        painter.save()
        font = painter.font()
        font.setPixelSize(16)
        painter.setFont(font)
        painter.setPen(QColor("#d3a542" if on else "#566072"))
        area.setLeft(area.right() - STAR_WIDTH)
        painter.drawText(area, Qt.AlignmentFlag.AlignCenter, "★" if on else "☆")
        painter.restore()


class MapList(QListWidget):
    starred = Signal(QListWidgetItem)

    def __init__(self):
        super().__init__()
        self.setItemDelegate(_Stars(self))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def _on_star(self, event) -> bool:
        item = self.itemAt(event.position().toPoint())
        if (item is None or event.button() != Qt.MouseButton.LeftButton
                or event.position().x() < self.visualItemRect(item).right() - STAR_WIDTH):
            return False
        self.starred.emit(item)
        return True

    def mousePressEvent(self, event) -> None:
        if not self._on_star(event):
            super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        # Two quick clicks on a star are two changes, and never choose the map.
        if not self._on_star(event):
            super().mouseDoubleClickEvent(event)


class HostingPage(QWidget):
    """Edits the active profile. Every change is written at once."""
    changed = Signal()
    check_online = Signal()
    scanned = Signal()
    search_online = Signal(str)
    open_page = Signal(str)
    news = Signal(str)  # a newer version, told once

    def __init__(self, config: Config):
        super().__init__()
        self.config = config
        self._loading = False
        self._scanner: Scanner | None = None
        self._rescan = False
        self._save_timer = QTimer(self, singleShot=True, interval=300)
        self._save_timer.timeout.connect(self.flush_save)
        self._files: list[maps.MapFile] = []
        self._online: list[str] = []
        self._told: set[str] = set()
        self._manual = False
        self._bound: list[tuple[str, QWidget]] = []

        self.profiles = QComboBox()
        self.profiles.setMinimumWidth(200)
        self.profiles.activated.connect(lambda _i: self._switch(self.profiles.currentText()))
        manage = QPushButton("Edit")
        menu = QMenu(manage)
        menu.addAction("New…", self._new)
        menu.addAction("Copy…", lambda: self._new(copy=True))
        menu.addAction("Delete", self._delete)
        manage.setMenu(menu)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Profile"))
        bar.addWidget(self.profiles)
        bar.addWidget(manage)
        bar.addStretch()

        columns = QHBoxLayout()
        columns.addWidget(self._map_box(), 5)
        columns.addWidget(self._options(), 6)
        layout = QVBoxLayout(self)
        layout.addLayout(bar)
        layout.addLayout(columns, 1)
        self.load()
        self.scan()

    # Maps
    def _map_box(self) -> QWidget:
        box = QGroupBox("Map")
        self.search = QLineEdit(placeholderText="Search your maps", clearButtonEnabled=True)
        self.search.textChanged.connect(self._filter)
        self.only_stars = QPushButton("★ Favourites")
        self.only_stars.setCheckable(True)
        self.only_stars.setToolTip("Show only your favourite maps")
        self.only_stars.toggled.connect(lambda _on: self._filter())
        self.found = MapList()
        self.found.starred.connect(self._star)
        self.found.itemChanged.connect(self._ticked)
        self.found.itemDoubleClicked.connect(
            lambda item: self._set_maps([item.data(Qt.ItemDataRole.UserRole)]))
        self.current = QLabel()
        self.current.setTextFormat(Qt.TextFormat.PlainText)
        self.current.setWordWrap(True)
        self.count = hint("")
        row = QHBoxLayout()
        row.addWidget(self.count, 1)
        row.addWidget(button("Browse…", self._browse))
        row.addWidget(button("Check for updates", self._check_updates,
                             tip="Look in your maps folder and online for newer versions"))
        layout = QVBoxLayout(box)
        self.about = hint("")
        self.newer = QLabel(wordWrap=True)
        self.switch = button("Switch", self._switch_version)
        self.update_row = QWidget()
        line = QHBoxLayout(self.update_row)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(self.newer, 1)
        line.addWidget(self.switch)
        self.find = button("Find it", self._find_online)
        line.addWidget(self.find)
        self.page = button("", self._open_page, primary=True)
        line.addWidget(self.page)
        layout.addWidget(self.current)
        layout.addWidget(self.about)
        layout.addWidget(self.update_row)
        line = QHBoxLayout()
        line.addWidget(self.search, 1)
        line.addWidget(self.only_stars)
        layout.addLayout(line)
        layout.addWidget(self.found, 1)
        layout.addWidget(hint("Double-click to host one map. Tick several to take turns. "
                              "Click a star to keep a map at the top."))
        layout.addLayout(row)
        return box

    def scan(self) -> None:
        folder = self.config.settings.maps_dir
        if not folder or not Path(folder).is_dir():
            self._rescan = False
            if self._files:
                self._files = []
                self._filter()
            self.count.setText("Set your Warcraft III maps folder in Settings.")
            return
        if self._scanner and self._scanner.isRunning():
            self._rescan = True
            return
        self._rescan = False
        self.count.setText("Looking for maps…")
        scanner = Scanner(folder, self)
        self._scanner = scanner
        scanner.done.connect(self._scanned)
        scanner.finished.connect(scanner.deleteLater)
        scanner.start()

    def finish(self) -> None:
        self._rescan = False
        if self._scanner is not None:
            try:
                self._scanner.wait()
            except RuntimeError:
                pass
            self._scanner = None

    def flush_save(self) -> None:
        if self._save_timer.isActive():
            self._save_timer.stop()
            self.config.save()

    def _scanned(self, files: list) -> None:
        self._scanner = None
        if files != self._files:
            self._files = files
            self._filter()
        self.count.setText(f"{len(files)} maps")
        self._show_update()
        self.scanned.emit()
        if self._rescan:
            self.scan()

    # Newer versions
    def _check_updates(self) -> None:
        self._manual = True
        self.scan()
        self.check_online.emit()

    def online_maps(self, names: list[str] | None) -> None:
        """Maps in open lobbies, or None when the list could not be read."""
        if names is not None:
            self._online = names
        self._show_update()
        if self._manual:
            self._manual = False
            self.count.setText("The online list could not be read." if names is None
                               else "Newer version found" if self._newer() else "No newer version found")

    def _newer(self) -> tuple[str, str, str | None] | None:
        """(chosen map, newer name, its path or None when it is only online)."""
        for path in self.config.profile.maps:
            title = Path(path).stem
            local = {f.title: str(f.path) for f in sorted(self._files, key=lambda f: not f.cloud_only)}
            here = maps.newest(title, list(local))
            there = maps.newest(here or title, [n.rsplit(".", 1)[0] for n in self._online])
            if there or here:
                return path, there or here, None if there else local[here]
        return None

    def _show_update(self) -> None:
        newer = self._newer()
        self.update_row.setVisible(newer is not None)
        if newer is None:
            return
        path, name, local = newer
        page = mapinfo.cached(Path(path)).page
        name = name.replace("_", " ")
        text = (f"<b>{escape(name)}</b> is in your maps folder." if local else
                f"<b>{escape(name)}</b> is out." + (
                    "" if page else " Look online, or join a lobby with it to get it."))
        self.newer.setText(text)
        self.switch.setVisible(local is not None)
        self.find.setVisible(local is None and page is None)
        self.page.setVisible(local is None and page is not None)
        if page:
            self.page.setText(f"Open {page[0]}")
            self.page.setToolTip(page[1])
        if name not in self._told:
            self._told.add(name)
            self.news.emit(f"Newer map version: {name}")

    def _find_online(self) -> None:
        newer = self._newer()
        if newer:
            self.search_online.emit(maps.rating_group(newer[1]))

    def _open_page(self) -> None:
        newer = self._newer()
        page = mapinfo.cached(Path(newer[0])).page if newer else None
        if page:
            self.open_page.emit(page[1])

    def file_names(self) -> set[str]:
        return {f.path.name.casefold() for f in self._files}

    def host_map(self, path: str) -> None:
        self._set_maps([path])

    def _switch_version(self) -> None:
        newer = self._newer()
        if newer and newer[2]:
            stars = self.config.settings.favourites
            if newer[0] in stars and newer[2] not in stars:
                stars[stars.index(newer[0])] = newer[2]
            self._set_maps([newer[2] if m == newer[0] else m for m in self.config.profile.maps])

    def _filter(self) -> None:
        words = self.search.text().casefold().split()
        base, chosen = Path(self.config.settings.maps_dir) if self.config.settings.maps_dir else None, self.config.profile.maps
        known = {str(f.path) for f in self._files}

        def rel(path: Path) -> str:
            if base is not None:
                try:
                    return str(path.relative_to(base)).casefold()
                except ValueError:
                    pass
            return path.name.casefold()
        shown = [f for f in self._files if all(w in rel(f.path) for w in words)]
        stars = set(self.config.settings.favourites)
        only = self.only_stars.isChecked()
        if only:
            shown = [f for f in shown if str(f.path) in stars]
        # chosen maps first, then favourites
        shown.sort(key=lambda f: (str(f.path) not in chosen, str(f.path) not in stars))
        rows = [] if words or only else [(m, Path(m).stem, m) for m in chosen if m not in known]
        rows += [(str(f.path), f.title + ("   (online only)" if f.cloud_only else ""),
                  f"{f.path}\n{f.size / 1e6:.1f} MB") for f in shown[:1500]]
        self.found.blockSignals(True)
        self.found.clear()
        for path, title, tip in rows:
            item = QListWidgetItem(title)
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(tip)
            item.setData(STAR, path in stars)
            item.setCheckState(Qt.CheckState.Checked if path in chosen else Qt.CheckState.Unchecked)
            self.found.addItem(item)
        self.found.blockSignals(False)
        self.count.setText("Click the star next to a map to add it here" if only and not stars
                           else f"{len(shown)} of {len(self._files)} maps")

    def _star(self, item: QListWidgetItem) -> None:
        path, stars = item.data(Qt.ItemDataRole.UserRole), self.config.settings.favourites
        on = path not in stars
        if on:
            stars.append(path)
        else:
            stars.remove(path)
        self.config.save()
        bar = self.found.verticalScrollBar()
        place = bar.value()
        self._filter()
        # The map moved to or from the top: keep the rows under the mouse where they were.
        bar.setValue(place + (1 if on else -1) if place else 0)

    def _ticked(self, item: QListWidgetItem) -> None:
        path, maps_now = item.data(Qt.ItemDataRole.UserRole), self.config.profile.maps
        on = item.checkState() == Qt.CheckState.Checked
        if on != (path in maps_now):
            self._choose([*maps_now, path] if on else [m for m in maps_now if m != path])
            self._store()  # the list keeps its order, so nothing jumps under the mouse

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose a map", self.config.settings.maps_dir,
                                              "Warcraft III maps (*.w3x *.w3m)")
        if path:
            self._set_maps([str(Path(path))])

    def _set_maps(self, paths: list[str]) -> None:
        self._choose(paths)
        self._filter()
        self._store(refresh_update=True)

    def _choose(self, paths: list[str]) -> None:
        players = mapinfo.cached(Path(paths[0])).players if paths else 0
        if self.config.choose(paths, players):
            self._show_values()

    # Options
    def _options(self) -> QWidget:
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(0, 0, 6, 0)

        form = self._group(layout, "Game")
        form.addRow("Game name", self._text("lobby_name"))
        self.preview = hint("")
        self.preview.setWordWrap(False)
        form.addRow("", self.preview)
        self.number = QCheckBox("Number the lobbies")
        self.number.toggled.connect(self._number_lobbies)
        self.next_number = self._number("counter", 1, 999999)
        self.next_number.setPrefix("next: #")
        line = QHBoxLayout()
        line.addWidget(self.number)
        line.addWidget(self.next_number)
        line.addStretch()
        form.addRow("", line)
        self.start = self._choice("start_mode", [
            ("When the lobby is full", "full"), ("At a number of players", "players"),
            ("Only when I say so", "manual")])
        form.addRow("Start the game", self.start)
        self.players = self._number("start_players", 1, 24)
        form.addRow("Players needed", self.players)
        self.game_form, self.balance = form, self._check("auto_balance", "Balance teams by rating first")
        form.addRow("", self.balance)
        form.addRow("", self._check("rehost", "Host the next lobby after each game"))
        form.addRow("", self._check("private", "Private game"))

        outer = layout
        self.more = QPushButton("More options")
        self.more.setCheckable(True)
        advanced = QWidget()
        advanced.hide()
        self.more.toggled.connect(advanced.setVisible)
        self.more.toggled.connect(
            lambda on: self.more.setText("Fewer options" if on else "More options"))
        outer.addWidget(self.more, 0, Qt.AlignmentFlag.AlignLeft)
        outer.addWidget(advanced)
        layout = QVBoxLayout(advanced)
        layout.setContentsMargins(0, 0, 0, 0)

        form = self._group(layout, "Lobby")
        pw = self._text("password")
        pw.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        form.addRow("Password", pw)
        form.addRow("Countdown before start", self._number("start_delay", 5, 300, " s",
                                                            tip="Includes the 5 seconds the game counts down"))
        form.addRow("Wait before the next lobby", self._number("rehost_delay", 0, 600, " s"))
        relist = self._number("relist_minutes", 0, 60, " min")
        relist.setSpecialValueText("Off")
        form.addRow("List again if nobody joins for", relist)
        form.addRow("", hint("Closes an empty slot and opens it at once, so that the game shows the lobby in the "
                             "list again. Public lobbies with two or more open slots only."))

        form = self._group(layout, "Your seat")
        form.addRow("You", self._choice("host_seat", [
            ("Play", "play"), ("Move to an observer slot", "observe")]))
        form.addRow("", self._check("leave_on_load", "Leave when the game loads"))
        form.addRow("", hint("Both need referees or full observers below."))

        form = self._group(layout, "Who may join")
        self.limits = form.parentWidget()
        form.addRow("Minimum rating", self._number("min_elo", 0, 5000))
        form.addRow("Minimum games recorded", self._number("min_games", 0, 1000))
        group = self._text("rating_group")
        self.group = group
        form.addRow("Rating group", group)
        form.addRow("", hint("Maps in the same group share ratings. Empty: all versions of a map."))

        form = self._group(layout, "Messages")
        form.addRow("Welcome", self._text("welcome"))
        form.addRow("Repeated message", self._text("announcement"))
        form.addRow("Repeat every", self._number("announcement_minutes", 1, 60, " min"))
        self.fields = hint("")
        form.addRow("", self.fields)

        form = self._group(layout, "Game settings")
        form.addRow("Speed", self._choice("speed", list(zip(protocol.SPEEDS, range(3)))))
        form.addRow("Observers", self._choice("observers", list(zip(protocol.OBSERVER_MODES, range(4)))))
        form.addRow("Visibility", self._choice(
            "visibility", list(zip(protocol.VISIBILITY_MODES, range(4)))))
        for name, label in (("lock_teams", "Lock teams"), ("teams_together", "Teams together"),
                            ("shared_control", "Full shared unit control"),
                            ("random_races", "Random races"), ("random_hero", "Random hero")):
            form.addRow("", self._check(name, label))
        outer.addStretch()

        area = QScrollArea(widgetResizable=True)
        area.setFrameShape(QScrollArea.Shape.NoFrame)
        area.setWidget(inner)
        return area

    @staticmethod
    def _group(layout: QVBoxLayout, title: str) -> QFormLayout:
        box = QGroupBox(title)
        layout.addWidget(box)
        form = QFormLayout(box)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        return form

    def _bind(self, name: str, widget, signal) -> QWidget:
        self._bound.append((name, widget))
        signal.connect(lambda *_: self._edited(name, widget))
        return widget

    def _text(self, name):
        w = QLineEdit()
        w.editingFinished.connect(self.flush_save)
        return self._bind(name, w, w.textEdited)

    def _number(self, name, low, high, suffix="", tip=""):
        w = QSpinBox(minimum=low, maximum=high, suffix=suffix, toolTip=tip)
        w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        no_wheel(w)
        return self._bind(name, w, w.valueChanged)

    def _check(self, name, label):
        w = QCheckBox(label)
        return self._bind(name, w, w.toggled)

    def _choice(self, name, options):
        w = QComboBox()
        for label, value in options:
            w.addItem(label, value)
        no_wheel(w)
        return self._bind(name, w, w.currentIndexChanged)

    def _edited(self, name: str, w) -> None:
        if self._loading:
            return
        value = (w.text() if isinstance(w, QLineEdit) else w.value() if isinstance(w, QSpinBox)
                 else w.isChecked() if isinstance(w, QCheckBox) else w.currentData())
        setattr(self.config.profile, name, value)
        if isinstance(w, QLineEdit):
            self._store(save_now=False, emit_changed=(name == "rating_group"))
        else:
            self._store()

    def _store(self, save_now: bool = True, refresh_update: bool = False,
               emit_changed: bool = True) -> None:
        if save_now:
            self._save_timer.stop()
            self.config.save()
        else:
            self._save_timer.start()
        self._derived()
        if refresh_update:
            self._show_update()
        if emit_changed:
            self.changed.emit()

    def _number_lobbies(self, on: bool) -> None:
        if self._loading:
            return
        p = self.config.profile
        p.lobby_name = numbered(p.lobby_name, on)
        if on:
            p.counter = 1
        self._show_values()
        self._store()

    def show_ratings(self) -> None:
        """Options that need ratings are only there while the host uses them."""
        on = self.config.settings.ratings
        self.game_form.setRowVisible(self.balance, on)
        self.limits.setVisible(on)
        self.fields.setText("{name} " + ("{elo} " if on else "")
                            + "{games} {players} {slots} {map} are filled in.")

    def _derived(self) -> None:
        p = self.config.profile
        title = Path(p.maps[0]).stem if p.maps else "Map"
        self.current.setText("Hosting: " + " → ".join(Path(m).stem for m in p.maps) if p.maps
                             else "No map chosen yet")
        info = mapinfo.cached(Path(p.maps[0])) if p.maps else mapinfo.MapInfo()
        people = f"{info.players} players" if info.players else ""
        parts = (info.layout, people, f"by {info.author}" if info.author else "")
        self.about.setText(" · ".join(filter(None, parts)))
        self.about.setVisible(any(parts))
        self.start.setItemText(0, "When the lobby is full" + (f" ({people})" if people else ""))
        shown = expand_lobby_name(p.lobby_name, p.counter, title)
        full = " ".join(
            p.lobby_name.replace("{n}", str(p.counter))
            .replace("{map}", title.replace("_", " "))
            .split()
        )
        truncated = bool(p.lobby_name.strip()) and shown != full
        suffix = f"  (shortened to {protocol.MAX_LOBBY_NAME_BYTES} bytes)" if truncated else ""
        self.preview.setText("Shown as: " + shown + suffix)
        on = "{n}" in p.lobby_name  # also when typed by hand
        self.number.blockSignals(True)
        self.number.setChecked(on)
        self.number.blockSignals(False)
        self.next_number.setVisible(on)
        self.players.setEnabled(p.start_mode == "players")
        self.group.setPlaceholderText(maps.rating_group(title) if p.maps else "")

    def load(self) -> None:
        """Show the active profile."""
        self.profiles.clear()
        self.profiles.addItems(sorted(self.config.profiles, key=str.casefold))
        self.profiles.setCurrentText(self.config.settings.active_profile)
        self._show_values()
        self.show_ratings()
        self._filter()
        self._derived()
        self._show_update()

    def _show_values(self) -> None:
        self._loading = True
        p = self.config.profile
        for name, w in self._bound:
            value = getattr(p, name)
            if isinstance(w, QLineEdit):
                w.setText(value)
            elif isinstance(w, QSpinBox):
                w.setValue(value)
            elif isinstance(w, QCheckBox):
                w.setChecked(value)
            else:
                w.setCurrentIndex(max(0, w.findData(value)))
        self._loading = False

    def refresh_counter(self) -> None:
        """The engine advances the number after each lobby."""
        widget = next(w for name, w in self._bound if name == "counter")
        if widget.value() != self.config.profile.counter and not widget.hasFocus():
            self._loading = True
            widget.setValue(self.config.profile.counter)
            self._loading = False
            self._derived()

    # Profiles
    def _switch(self, name: str) -> None:
        self.flush_save()
        self.config.settings.active_profile = name
        self.config.save()
        self.load()
        self.changed.emit()

    def _new(self, copy: bool = False) -> None:
        name, ok = QInputDialog.getText(self, "New profile", "Profile name")
        name = name.strip()
        if not ok or not name:
            return
        if name in self.config.profiles:
            QMessageBox.information(self, "New profile", "A profile with this name already exists.")
            return
        old = self.config.profile
        self.config.profiles[name] = replace(old, maps=list(old.maps)) if copy else Profile()
        self._switch(name)

    def _delete(self) -> None:
        name = self.config.settings.active_profile
        if len(self.config.profiles) == 1:
            QMessageBox.information(self, "Delete profile", "This is the only profile.")
        elif QMessageBox.question(self, "Delete profile", f"Delete “{name}”?") == \
                QMessageBox.StandardButton.Yes:
            del self.config.profiles[name]
            self._switch(next(iter(self.config.profiles)))
