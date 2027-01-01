from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from . import __version__, backup, system
from .bridge import Bridge
from .config import Config, data_dir
from .engine import Engine
from .store import Store
from .trace import Trace
from .ui.theme import STYLE
from .ui.window import MainWindow
from .webui import PORT


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lobby host for Warcraft III: Reforged")
    parser.add_argument("--demo", action="store_true",
                        help="try the tool against a simulated game, with separate data")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    app.setStyleSheet(STYLE)
    if args.demo:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            return run(app, Path(folder), demo=True)
    return run(app, data_dir(), demo=False)


def run(app: QApplication, folder: Path, demo: bool) -> int:
    bridge = Bridge(port=0 if demo else PORT)
    if not bridge.listening:
        QMessageBox.critical(None, "WC3 Host Tool",
                             f"Port {PORT} is in use. WC3 Host Tool is probably already running.")
        return 1
    restored = backup.apply_pending(folder, str(system.find_maps() or ""))
    config = Config(folder)
    settings = config.settings
    if demo:
        _prepare_demo(config, folder)
    else:
        settings.install_dir = settings.install_dir or str(system.find_install() or "")
    settings.maps_dir = settings.maps_dir or str(system.find_maps() or "")
    config.save()

    store = Store(folder / "host.sqlite3")
    store.close_unfinished()
    trace = Trace(folder / "game.log")

    def send(message: str, payload: dict) -> None:
        trace.sent(message, payload)
        bridge.send(message, payload)
    engine = Engine(config, store, send)
    window = MainWindow(config, engine, demo)
    bridge.connected.connect(lambda: trace.note("connected"))
    bridge.disconnected.connect(lambda: trace.note("disconnected"))
    bridge.message.connect(trace.received)
    bridge.connected.connect(engine.connected)
    bridge.disconnected.connect(engine.disconnected)
    bridge.message.connect(engine.handle)
    bridge.problem.connect(lambda text: engine.on_log(text))
    if demo:
        from .simulator import FakeGame
        window.fake = FakeGame(bridge.port, interval=1500, game_ms=8000, parent=window)
    window.show()
    if restored:
        QMessageBox.information(window, "Restore a backup", restored)
    code = app.exec()
    bridge.close()
    store.close()
    trace.close()
    return code


def _prepare_demo(config: Config, folder: Path) -> None:
    maps = folder / "Maps"
    maps.mkdir()
    for name in ("Demo_Arena_1.2.w3x", "Demo_Tower_Defense_v3.w3x", "Demo_Castle_War_2.0b.w3x"):
        (maps / name).write_bytes(b"")
    config.settings.maps_dir = str(maps)
    config.settings.min_game_minutes = 0
    profile = config.profile
    profile.maps = [str(maps / "Demo_Arena_1.2.w3x")]
    profile.start_delay, profile.rehost_delay, profile.auto_balance = 5, 5, True
    profile.rehost = True
