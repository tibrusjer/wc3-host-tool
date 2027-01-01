"""The whole chain over real sockets, against the simulated game."""
import time

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtNetwork import QNetworkRequest
from PySide6.QtWebSockets import QWebSocket
from PySide6.QtWidgets import QApplication

from wc3host.bridge import Bridge
from wc3host.config import Config
from wc3host.engine import Engine, Phase
from wc3host.simulator import NAMES, FakeGame
from wc3host.store import Store


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def until(app, condition, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return
        time.sleep(0.005)
    pytest.fail("timed out")


def test_host_a_game_end_to_end(app, tmp_path):
    config = Config(tmp_path)
    path = tmp_path / "Arena 1.2.w3x"
    path.write_bytes(b"")
    config.profile.maps = [str(path)]
    config.settings.ratings = True
    config.profile.rehost = True
    config.profile.start_delay, config.profile.auto_balance = 3, True
    config.settings.min_game_minutes, config.settings.auto_apply_results = 0, True
    store = Store(":memory:")
    store.set_elo("DemoHost#1000", "arena", 2400)
    store.set_elo(NAMES[0], "arena", 2400)
    bridge = Bridge(port=0)
    engine = Engine(config, store, bridge.send)
    bridge.connected.connect(engine.connected)
    bridge.disconnected.connect(engine.disconnected)
    bridge.message.connect(engine.handle)
    game = FakeGame(bridge.port, team_size=2)
    until(app, lambda: engine.phase is Phase.IDLE)

    def tick(condition):
        return lambda: (engine.tick(), condition())[1]

    assert engine.start_hosting() is None
    until(app, tick(lambda: engine.managing))
    for name in NAMES[:3]:
        game.join(name)
    until(app, tick(lambda: engine.phase is Phase.COOLDOWN), 15)
    until(app, lambda: store.games()[0].suggested is not None)
    assert store.games()[0].status == "pending"  # a first report is never applied unasked
    store.rate(store.games()[0].id, store.games()[0].suggested)
    result = store.games()[0]
    strong = [t for t, m in result.teams.items() if "DemoHost#1000" in m or NAMES[0] in m]
    assert len(strong) == 2  # the two strong players were separated
    assert sum(result.deltas.values()) == pytest.approx(0, abs=0.5)
    bridge.close()


@pytest.mark.parametrize("origin", ["https://evil.example", "http://127.0.0.1.evil.example", ""])
def test_websites_cannot_connect(app, origin):
    bridge = Bridge(port=0)
    page, seen = QWebSocket(origin), []
    page.connected.connect(lambda: seen.append("in"))
    page.errorOccurred.connect(lambda _e: seen.append("refused"))
    page.disconnected.connect(lambda: seen.append("refused"))
    page.open(QNetworkRequest(QUrl(f"ws://127.0.0.1:{bridge.port}")))
    until(app, lambda: seen)
    assert seen[0] == "refused"
    bridge.close()
