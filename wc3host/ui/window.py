from __future__ import annotations

from time import monotonic

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox, QScrollArea,
                               QStackedWidget, QSystemTrayIcon, QTabWidget, QVBoxLayout, QWidget)

from .. import replay, system
from ..config import Config
from ..discord import Discord, lobby_message
from ..engine import Engine, Phase
from ..online import OpenLobbies
from ..updates import DOWNLOAD, AppUpdates
from .browse import BrowsePage
from .hosting import HostingPage
from .leavers import LeaverDialog
from .lobby import LobbyPage
from .players import PlayersPage
from .settings import SettingsPage
from .icon import app_icon
from .widgets import button


MAP_CHECK = 20 * 60  # seconds between looks for newer map versions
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
        self.browse = BrowsePage(config)

        self.dot = QLabel("●")
        self.status = QLabel()
        self.status.setObjectName("title")
        self.latest = QLabel()  # newest activity, also readable without a lobby
        self.latest.setObjectName("hint")
        self.launch = button("Launch Warcraft III", self._launch)
        self.view = button("Game setup", self._switch_view)
        self.small = button("Compact", self._toggle_compact,
                            tip="A small window that stays on top, with the lobby only")
        self.compact = False
        self.host = button("Start hosting", self._toggle, primary=True)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(self.status)
        words.addWidget(self.latest)
        top = QHBoxLayout()
        top.addWidget(self.dot)
        top.addLayout(words, 1)
        for b in (self.view, self.launch, self.small, self.host):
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

        self.update_banner = QFrame(objectName="banner")
        row = QHBoxLayout(self.update_banner)
        self.update_text = QLabel()
        row.addWidget(self.update_text)
        row.addStretch()
        row.addWidget(button("Open download page", self._open_download, primary=True))
        row.addWidget(button("Not now", self.update_banner.hide))
        self.update_banner.hide()

        self.tabs = QTabWidget()
        for page, title in ((self.stage, "Host"), (self.browse, "Find maps"),
                            (self.players, "Players"),
                            (self._scrolled(self.settings), "Settings")):
            self.tabs.addTab(page, title)
        center = QWidget()
        layout = QVBoxLayout(center)
        layout.addLayout(top)
        layout.addWidget(self.banner)
        layout.addWidget(self.update_banner)
        layout.addWidget(self.tabs, 1)
        self.setCentralWidget(center)

        engine.on_log = self._log
        engine.on_chat = self.lobby.chat
        engine.on_games = self.players.refresh
        engine.on_ratings = self._ratings_changed
        engine.on_lists = self._ratings_changed
        engine.on_alert = self._alert
        engine.on_milestone = self._milestone
        engine.on_game_over = self._read_replay
        engine.on_early_leavers = self._ask_about_leavers
        self.replays = None if demo else system.find_replays()
        self.discord = Discord(self._log, self)
        self.settings.discord_test.connect(
            lambda: self.discord.send(config.settings.discord_url, "WC3 Host Tool is connected."))
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip("WC3 Host Tool")
        self.tray.activated.connect(lambda _r: self._to_front())
        self.tray.messageClicked.connect(self._to_front)
        self.tray.show()
        self.setWindowIcon(app_icon())
        self.settings.changed.connect(self._check_link)
        self.settings.ratings_changed.connect(self._ratings_switched)
        self.settings.maps_changed.connect(self.hosting.scan)
        self.hosting.changed.connect(lambda: self.lobby.refresh(force=True))
        self.online = OpenLobbies(self)
        self.online.found.connect(self.hosting.online_maps)
        self.online.failed.connect(lambda: self.hosting.online_maps(None))
        self.hosting.check_online.connect(self.online.check)
        self.hosting.news.connect(self._log)
        self.hosting.scanned.connect(lambda: self.browse.set_owned(self.hosting.file_names()))
        self.hosting.search_online.connect(self._find_map)
        self.hosting.open_page.connect(self._open_map_page)
        self.browse.noticed.connect(self._log)
        self.browse.added.connect(lambda _path: self.hosting.scan())
        self.browse.host.connect(self._host_map)
        self.app_updates = AppUpdates(self)
        self.app_updates.available.connect(self._app_update)
        self.app_updates.current.connect(lambda: self.settings.app_state(", the newest"))
        self.app_updates.failed.connect(lambda: self.settings.app_state(". GitHub could not be reached"))
        self.settings.app_check.connect(self.app_updates.check)
        self.map_timer = QTimer(self, interval=MAP_CHECK * 1000)
        self.map_timer.timeout.connect(self._check_maps)
        if not demo:
            self.map_timer.start()
            if config.settings.check_app:
                QTimer.singleShot(5000, self, self.app_updates.check)
            QTimer.singleShot(3000, self, self._check_maps)
            QTimer.singleShot(1000, self, self._read_old_replays)
        self._check_link()
        self._running_since: float | None = None
        self._next_look = 0.0
        self.timer = QTimer(self, interval=250)
        self.timer.timeout.connect(self._tick)
        self.timer.start()
        self._tick()

    def _app_update(self, version: str) -> None:
        self.settings.app_state(f". Version {version} is available")
        self.update_text.setText(f"WC3 Host Tool {version} is available.")
        self.update_banner.show()

    def _open_download(self) -> None:
        self.browse.open(DOWNLOAD)

    def _find_map(self, words: str) -> None:
        self.tabs.setCurrentWidget(self.browse)
        self.browse.look_for(words)

    def _open_map_page(self, url: str) -> None:
        self.tabs.setCurrentWidget(self.browse)
        self.browse.get_from(url)

    def _host_map(self, path: str) -> None:
        self.hosting.host_map(path)
        self.tabs.setCurrentWidget(self.stage)
        self.stage.setCurrentWidget(self.hosting)

    def _check_maps(self) -> None:
        self.hosting.scan()
        if self.engine.config.settings.check_maps and self.engine.config.profile.maps:
            self.online.check()

    def _read_old_replays(self) -> None:
        """Statistics for games recorded before the tool read them."""
        if self.replays is None:
            return
        for game in self.engine.store.games(20):
            if game.stats is None and game.status != "running":
                members = {m.casefold() for team in game.teams.values() for m in team}
                found = replay.find_saved(self.replays, game.lobby, members, game.started)
                if found:
                    self.engine.replay_read(game.id, found, fresh=False)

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
        color = "#c25b56" if e.phase is Phase.OFFLINE else "#69b36b"
        self.dot.setStyleSheet(f"color: {color}; font-size: 14pt;")
        self.launch.setVisible(offline and not running and not self.compact)
        self.host.setText("Stop hosting" if e.hosting else "Start hosting")
        self.host.setEnabled(e.hosting or e.phase is not Phase.OFFLINE)
        active = e.hosting or e.lobby is not None
        if active != self._active and not self.compact:  # switch once, then respect the host's own choice
            self._active = active
            self.stage.setCurrentWidget(self.lobby if active else self.hosting)
        self.view.setVisible(active and not self.compact)
        self.view.setText("Game setup" if self.stage.currentWidget() is self.lobby else "Lobby")
        self.lobby.refresh()
        self.hosting.refresh_counter()

    @staticmethod
    def _scrolled(page: QWidget) -> QScrollArea:
        area = QScrollArea(widgetResizable=True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(page)
        return area

    def _toggle_compact(self) -> None:
        self.compact = on = not self.compact
        if on:
            self._full_size = self.size()
            self.tabs.setCurrentWidget(self.stage)
            self.stage.setCurrentWidget(self.lobby)
        else:
            self._active = None  # choose the right view again
        self.tabs.tabBar().setVisible(not on)
        self.lobby.set_compact(on)
        self.small.setText("Full view" if on else "Compact")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        self.show()  # changing the flag hides the window
        self.resize(QSize(520, 480) if on else self._full_size)
        self.refresh()

    def _to_front(self) -> None:
        self.showNormal() if self.isMinimized() else self.show()
        self.raise_()
        self.activateWindow()

    def _alert(self, title: str, text: str) -> None:
        if self.engine.config.settings.alerts:
            system.play_alert()
            self.tray.showMessage(title, text, self.tray.icon(), 8000)

    def _ask_about_leavers(self, leaves: list, length: float) -> None:
        # Not modal: hosting goes on while the question is open.
        dialog = LeaverDialog(leaves, length, self)
        dialog.banned.connect(lambda name, reason: self.engine.ban(name, reason, "host"))
        self._alert("Early leavers", ", ".join(l.name for l in leaves))
        dialog.show()

    def _milestone(self, kind: str) -> None:
        lobby, config = self.engine.lobby, self.engine.config
        if self.demo or not config.settings.discord_url or config.profile.private:
            return
        self.discord.send(config.settings.discord_url, lobby_message(kind, lobby))

    def _read_replay(self, game_id: int, attempt: int = 0) -> None:
        """The game writes the replay a little after the match, so look a few times."""
        waits = (4, 10, 25)
        if self.replays is None or attempt == len(waits):
            return

        def look() -> None:
            game = self.engine.store.game(game_id)
            members = {m.casefold() for team in game.teams.values() for m in team}
            found = replay.find_for(self.replays, game.lobby, members, game.started)
            if found:
                self.engine.replay_read(game_id, found)
            else:
                self._read_replay(game_id, attempt + 1)
        QTimer.singleShot(waits[attempt] * 1000, self, look)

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

    def _ratings_switched(self) -> None:
        if not self.engine.ratings:
            self.engine.auto_balance = False
        self.hosting.show_ratings()
        self._ratings_changed()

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
        self.tray.hide()
        self.hosting.finish()
        super().closeEvent(event)
