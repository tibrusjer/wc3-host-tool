from __future__ import annotations

from time import monotonic

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QStackedWidget, QTabWidget,
                               QVBoxLayout, QWidget)

from .. import system
from ..config import Config
from ..engine import Engine, Phase
from .hosting import HostingPage
from .lobby import LobbyPage
from .players import PlayersPage
from .settings import SettingsPage
from .widgets import button


CONNECT_GRACE = 30  # seconds a running game gets to report in


def offline_status(running_for: float | None, linked: bool) -> str:
    """What to tell the host while there is no connection. None: the game is not running."""
    if running_for is None:
        return "Warcraft III is not running"
    if not linked:
        return "Warcraft III is running. Install the link, then restart the game"
    if running_for < CONNECT_GRACE:
        return "Warcraft III is running, connecting…"
    return "Warcraft III is running without the link. Restart the game"


class MainWindow(QMainWindow):
    def __init__(self, config: Config, engine: Engine, demo: bool = False):
        super().__init__()
        self.engine, self.demo = engine, demo
        self.setWindowTitle("WC3 Host Tool" + (" (demo, simulated game)" if demo else ""))
        self.resize(1180, 760)

        self.lobby = LobbyPage(engine)
        self.hosting = HostingPage(config)
        self.players = PlayersPage(engine)
        self.settings = SettingsPage(config, demo)

        self.dot = QLabel("●")
        self.status = QLabel()
        self.status.setObjectName("title")
        self.latest = QLabel()  # newest activity, also readable without a lobby
        self.latest.setObjectName("hint")
        self.launch = button("Launch Warcraft III", self._launch)
        self.view = button("Game setup", self._switch_view)
        self.host = button("Start hosting", self._toggle, primary=True)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(self.status)
        words.addWidget(self.latest)
        top = QHBoxLayout()
        top.addWidget(self.dot)
        top.addLayout(words, 1)
        for b in (self.view, self.launch, self.host):
            top.addWidget(b)

        # One place to host: the setup, replaced by the lobby while there is one.
        self.stage = QStackedWidget()
        self.stage.addWidget(self.hosting)
        self.stage.addWidget(self.lobby)
        self._active = False

        self.banner = QFrame(objectName="banner")
        row = QHBoxLayout(self.banner)
        row.addWidget(QLabel("The link to Warcraft III is not installed yet."))
        row.addStretch()
        row.addWidget(button("Install link", self.settings.install))

        self.tabs = QTabWidget()
        for page, title in ((self.stage, "Host"), (self.players, "Players"),
                            (self.settings, "Settings")):
            self.tabs.addTab(page, title)
        center = QWidget()
        layout = QVBoxLayout(center)
        layout.addLayout(top)
        layout.addWidget(self.banner)
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(center)

        engine.on_log = self._log
        engine.on_chat = self.lobby.chat
        engine.on_games = self.players.refresh
        engine.on_ratings = self._ratings_changed
        engine.on_lists = self.players.refresh
        self.settings.changed.connect(self._check_link)
        self.settings.maps_changed.connect(self.hosting.scan)
        self.hosting.changed.connect(lambda: self.lobby.refresh(force=True))
        self._check_link()
        self._running_since: float | None = None
        self._next_look = 0.0
        self.timer = QTimer(self, interval=250)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        self._tick()

    def _tick(self) -> None:
        self.engine.tick()
        self._look_for_game()
        self.refresh()

    def _look_for_game(self) -> None:
        now = monotonic()
        if self.demo or now < self._next_look:
            return
        self._next_look = now + 2
        if self.engine.phase is not Phase.OFFLINE:
            self._running_since = None  # a lost connection gets a new grace period
        elif not system.is_running():
            self._running_since = None
        elif self._running_since is None:
            self._running_since = now

    def refresh(self) -> None:
        e = self.engine
        offline = e.phase is Phase.OFFLINE and not self.demo
        running = self._running_since is not None
        self.status.setText(offline_status(
            monotonic() - self._running_since if running else None, self._linked)
            if offline else e.status())
        color = {Phase.OFFLINE: "#c25b56", Phase.IDLE: "#93a0b4"}.get(e.phase, "#69b36b")
        self.dot.setStyleSheet(f"color: {color}; font-size: 14pt;")
        self.launch.setVisible(offline and not running)
        self.host.setText("Stop hosting" if e.hosting else "Start hosting")
        self.host.setEnabled(e.hosting or e.phase is not Phase.OFFLINE)
        active = e.hosting or e.lobby is not None
        if active != self._active:  # switch once, then respect the host's own choice
            self._active = active
            self.stage.setCurrentWidget(self.lobby if active else self.hosting)
        self.view.setVisible(active)
        self.view.setText("Game setup" if self.stage.currentWidget() is self.lobby else "Lobby")
        self.lobby.refresh()
        self.hosting.refresh_counter()

    def _switch_view(self) -> None:
        showing = self.tabs.currentWidget() is self.stage
        self.tabs.setCurrentWidget(self.stage)
        if showing:
            self.stage.setCurrentWidget(
                self.hosting if self.stage.currentWidget() is self.lobby else self.lobby)
        self.refresh()

    def _log(self, text: str) -> None:
        self.latest.setText(text)
        self.lobby.log(text)

    def _ratings_changed(self) -> None:
        self.players.refresh()
        self.lobby.refresh(force=True)

    def _check_link(self) -> None:
        self._linked = self.settings.linked()
        self.banner.setVisible(not self.demo and not self._linked)

    def _toggle(self) -> None:
        if self.engine.hosting:
            self.engine.stop_hosting()
        else:
            problem = self.engine.start_hosting()
            if problem:
                QMessageBox.information(self, "Start hosting", problem)
            else:
                self.tabs.setCurrentWidget(self.stage)
        self.refresh()

    def _launch(self) -> None:
        if not system.launch_game():
            QMessageBox.information(self, "Launch Warcraft III",
                                    "Battle.net was not found. Start Warcraft III yourself.")

    def closeEvent(self, event) -> None:
        self.timer.stop()
        self.hosting.finish()
        super().closeEvent(event)
