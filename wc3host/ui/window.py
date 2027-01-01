from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QTabWidget,
                               QVBoxLayout, QWidget)

from .. import system
from ..config import Config
from ..engine import Engine, Phase
from .hosting import HostingPage
from .lobby import LobbyPage
from .records import AccessPage, RatingsPage, ResultsPage
from .settings import SettingsPage
from .widgets import button


class MainWindow(QMainWindow):
    def __init__(self, config: Config, engine: Engine, demo: bool = False):
        super().__init__()
        self.engine, self.demo = engine, demo
        self.setWindowTitle("WC3 Host Tool" + (" (demo, simulated game)" if demo else ""))
        self.resize(1180, 760)

        self.lobby = LobbyPage(engine)
        self.hosting = HostingPage(config)
        self.results = ResultsPage(engine)
        self.ratings = RatingsPage(engine)
        self.access = AccessPage(engine)
        self.settings = SettingsPage(config, demo)

        self.dot = QLabel("●")
        self.status = QLabel()
        self.status.setObjectName("title")
        self.launch = button("Launch Warcraft III", self._launch)
        self.host = button("Start hosting", self._toggle, primary=True)
        top = QHBoxLayout()
        top.addWidget(self.dot)
        top.addWidget(self.status)
        top.addStretch()
        top.addWidget(self.launch)
        top.addWidget(self.host)

        self.banner = QFrame(objectName="banner")
        row = QHBoxLayout(self.banner)
        row.addWidget(QLabel("The link to Warcraft III is not installed yet."))
        row.addStretch()
        row.addWidget(button("Install link", self.settings.install))

        self.tabs = QTabWidget()
        for page, title in ((self.lobby, "Lobby"), (self.hosting, "Hosting"),
                            (self.results, "Results"), (self.ratings, "Ratings"),
                            (self.access, "Bans and admins"), (self.settings, "Settings")):
            self.tabs.addTab(page, title)
        center = QWidget()
        layout = QVBoxLayout(center)
        layout.addLayout(top)
        layout.addWidget(self.banner)
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(center)

        engine.on_log = self.lobby.log
        engine.on_chat = self.lobby.chat
        engine.on_games = self.results.refresh
        engine.on_ratings = self._ratings_changed
        engine.on_lists = self.access.refresh
        self.settings.changed.connect(self._check_link)
        self.settings.maps_changed.connect(self.hosting.scan)
        self.hosting.changed.connect(lambda: self.lobby.refresh(force=True))
        self._check_link()
        self.timer = QTimer(self, interval=250)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        self._tick()

    def _tick(self) -> None:
        self.engine.tick()
        self.refresh()

    def refresh(self) -> None:
        e = self.engine
        self.status.setText(e.status())
        color = {Phase.OFFLINE: "#c25b56", Phase.IDLE: "#93a0b4"}.get(e.phase, "#69b36b")
        self.dot.setStyleSheet(f"color: {color}; font-size: 14pt;")
        self.launch.setVisible(e.phase is Phase.OFFLINE and not self.demo)
        self.host.setText("Stop hosting" if e.hosting else "Start hosting")
        self.host.setEnabled(e.hosting or e.phase is not Phase.OFFLINE)
        self.lobby.refresh()
        self.hosting.refresh_counter()

    def _ratings_changed(self) -> None:
        self.ratings.refresh()
        self.lobby.refresh(force=True)

    def _check_link(self) -> None:
        self.banner.setVisible(not self.demo and not self.settings.linked())

    def _toggle(self) -> None:
        if self.engine.hosting:
            self.engine.stop_hosting()
        else:
            problem = self.engine.start_hosting()
            if problem:
                QMessageBox.information(self, "Start hosting", problem)
            else:
                self.tabs.setCurrentWidget(self.lobby)
        self.refresh()

    def _launch(self) -> None:
        if not system.launch_game():
            QMessageBox.information(self, "Launch Warcraft III",
                                    "Battle.net was not found. Start Warcraft III yourself.")

    def closeEvent(self, event) -> None:
        self.timer.stop()
        self.hosting.finish()
        super().closeEvent(event)
