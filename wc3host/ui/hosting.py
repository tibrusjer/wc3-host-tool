from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMenu, QMessageBox, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from .. import maps, protocol
from ..config import Config, Profile, expand_lobby_name
from .widgets import button, hint


class Scanner(QThread):
    done = Signal(list)

    def __init__(self, folder: str, parent):
        super().__init__(parent)
        self.folder = folder

    def run(self) -> None:
        self.done.emit(maps.scan(Path(self.folder)))


class HostingPage(QWidget):
    """Edits the active profile. Every change is written at once."""
    changed = Signal()

    def __init__(self, config: Config):
        super().__init__()
        self.config = config
        self._loading = False
        self._scanner: Scanner | None = None
        self._files: list[maps.MapFile] = []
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
        self.found = QListWidget()
        self.found.itemChanged.connect(self._ticked)
        self.found.itemDoubleClicked.connect(
            lambda item: self._set_maps([item.data(Qt.ItemDataRole.UserRole)]))
        self.current = QLabel()
        self.current.setWordWrap(True)
        self.count = hint("")
        row = QHBoxLayout()
        row.addWidget(self.count, 1)
        row.addWidget(button("Browse…", self._browse))
        row.addWidget(button("Rescan", self.scan))
        layout = QVBoxLayout(box)
        layout.addWidget(self.current)
        layout.addWidget(self.search)
        layout.addWidget(self.found, 1)
        layout.addWidget(hint("Double-click to host one map. Tick several to take turns."))
        layout.addLayout(row)
        return box

    def scan(self) -> None:
        folder = self.config.settings.maps_dir
        if not folder or not Path(folder).is_dir():
            self.count.setText("Set your Warcraft III maps folder in Settings.")
            return
        if self._scanner and self._scanner.isRunning():
            return
        self.count.setText("Looking for maps…")
        self._scanner = Scanner(folder, self)
        self._scanner.done.connect(self._scanned)
        self._scanner.start()

    def finish(self) -> None:
        if self._scanner:
            self._scanner.wait()

    def _scanned(self, files: list) -> None:
        self._files = files
        self._filter()

    def _filter(self) -> None:
        words = self.search.text().casefold().split()
        base, chosen = self.config.settings.maps_dir, self.config.profile.maps
        known = {str(f.path) for f in self._files}
        shown = [f for f in self._files
                 if all(w in str(f.path)[len(base):].casefold() for w in words)]
        shown.sort(key=lambda f: str(f.path) not in chosen)  # chosen maps first
        rows = [] if words else [(m, Path(m).stem, m) for m in chosen if m not in known]
        rows += [(str(f.path), f.title + ("   (online only)" if f.cloud_only else ""),
                  f"{f.path}\n{f.size / 1e6:.1f} MB") for f in shown[:1500]]
        self.found.blockSignals(True)
        self.found.clear()
        for path, title, tip in rows:
            item = QListWidgetItem(title)
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(tip)
            item.setCheckState(Qt.CheckState.Checked if path in chosen else Qt.CheckState.Unchecked)
            self.found.addItem(item)
        self.found.blockSignals(False)
        self.count.setText(f"{len(shown)} of {len(self._files)} maps")

    def _ticked(self, item: QListWidgetItem) -> None:
        path, maps_now = item.data(Qt.ItemDataRole.UserRole), self.config.profile.maps
        on = item.checkState() == Qt.CheckState.Checked
        if on != (path in maps_now):
            self.config.profile.maps = ([*maps_now, path] if on
                                        else [m for m in maps_now if m != path])
            self._store()  # the list keeps its order, so nothing jumps under the mouse

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose a map", self.config.settings.maps_dir,
                                              "Warcraft III maps (*.w3x *.w3m)")
        if path:
            self._set_maps([str(Path(path))])

    def _set_maps(self, paths: list[str]) -> None:
        self.config.profile.maps = paths
        self._filter()
        self._store()

    # Options
    def _options(self) -> QWidget:
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(0, 0, 6, 0)

        form = self._group(layout, "Game")
        form.addRow("Game name", self._text("lobby_name"))
        self.preview = hint("")
        form.addRow("", self.preview)
        form.addRow("Start the game", self._choice("start_mode", [
            ("When the lobby is full", "full"), ("At a number of players", "players"),
            ("Only when I say so", "manual")]))
        self.players = self._number("start_players", 1, 24)
        form.addRow("Players needed", self.players)
        form.addRow("", self._check("auto_balance", "Balance teams by rating first"))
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
        form.addRow("Next number {n}", self._number("counter", 1, 999999))
        form.addRow("Password", self._text("password"))
        form.addRow("Countdown before start", self._number("start_delay", 3, 300, " s"))
        form.addRow("Wait before the next lobby", self._number("rehost_delay", 0, 600, " s"))

        form = self._group(layout, "Your seat")
        form.addRow("You", self._choice("host_seat", [
            ("Play", "play"), ("Move to an observer slot", "observe")]))
        form.addRow("", self._check("leave_on_load", "Leave when the game loads and host the next one"))
        form.addRow("", hint("Both need referees or full observers below."))

        form = self._group(layout, "Who may join")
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
        form.addRow("", hint("{name} {elo} {games} {players} {slots} {map} are filled in."))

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
        return self._bind(name, w, w.textEdited)

    def _number(self, name, low, high, suffix=""):
        w = QSpinBox(minimum=low, maximum=high, suffix=suffix)
        w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        w.wheelEvent = lambda event: event.ignore()  # scrolling the form must not edit values
        return self._bind(name, w, w.valueChanged)

    def _check(self, name, label):
        w = QCheckBox(label)
        return self._bind(name, w, w.toggled)

    def _choice(self, name, options):
        w = QComboBox()
        for label, value in options:
            w.addItem(label, value)
        w.wheelEvent = lambda event: event.ignore()
        return self._bind(name, w, w.currentIndexChanged)

    def _edited(self, name: str, w) -> None:
        if self._loading:
            return
        value = (w.text() if isinstance(w, QLineEdit) else w.value() if isinstance(w, QSpinBox)
                 else w.isChecked() if isinstance(w, QCheckBox) else w.currentData())
        setattr(self.config.profile, name, value)
        self._store()

    def _store(self) -> None:
        self.config.save()
        self._derived()
        self.changed.emit()

    def _derived(self) -> None:
        p = self.config.profile
        title = Path(p.maps[0]).stem if p.maps else "Map"
        self.current.setText("Hosting: " + " → ".join(Path(m).stem for m in p.maps) if p.maps
                             else "No map chosen yet")
        self.preview.setText("Shown as: " + expand_lobby_name(p.lobby_name, p.counter, title))
        self.players.setEnabled(p.start_mode == "players")
        self.group.setPlaceholderText(maps.rating_group(title) if p.maps else "")

    def load(self) -> None:
        """Show the active profile."""
        self._loading = True
        self.profiles.clear()
        self.profiles.addItems(sorted(self.config.profiles, key=str.casefold))
        self.profiles.setCurrentText(self.config.settings.active_profile)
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
        self._filter()
        self._derived()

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
