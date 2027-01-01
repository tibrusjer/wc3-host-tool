import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from wc3host.config import Config
from wc3host.engine import Engine
from wc3host.store import Store
from wc3host.ui.window import MainWindow


@pytest.fixture
def window(tmp_path):
    app = QApplication.instance() or QApplication([])
    config = Config(tmp_path)
    for name in "AB":
        (tmp_path / f"{name}.w3x").write_bytes(b"")
    config.settings.maps_dir = str(tmp_path)
    w = MainWindow(config, Engine(config, Store(":memory:"), lambda *_: None), demo=True)
    w.hosting.finish()
    app.processEvents()
    yield w
    w.close()


def lobby(window):
    window.engine.handle({"messageType": "GameLobbySetup", "payload": {
        "isHost": True, "lobbyName": "L", "mapData": {"mapPath": "A.w3x"}, "players": [
            {"slot": 0, "slotStatus": 2, "slotType": 0, "team": 0, "name": "Me#1", "isSelf": True}]}})
    window.refresh()


def test_host_tab_follows_the_lobby_but_respects_a_manual_switch(window):
    assert [window.tabs.tabText(i) for i in range(window.tabs.count())] == ["Host", "Players", "Settings"]
    assert window.stage.currentWidget() is window.hosting
    window.engine.connected()
    lobby(window)
    assert window.stage.currentWidget() is window.lobby
    window._switch_view()
    window.refresh()
    assert window.stage.currentWidget() is window.hosting
    window.engine.handle({"messageType": "MultiplayerGameLeave", "payload": {}})
    window.refresh()
    assert window.stage.currentWidget() is window.hosting and window.view.isHidden()


def test_ticking_rotates_and_double_click_picks_one(window):
    page, profile = window.hosting, window.hosting.config.profile
    for row in (1, 0):
        page.found.item(row).setCheckState(Qt.CheckState.Checked)
    assert [m[-5:] for m in profile.maps] == ["B.w3x", "A.w3x"]
    page.found.item(0).setCheckState(Qt.CheckState.Unchecked)
    assert len(profile.maps) == 1
    page.found.itemDoubleClicked.emit(page.found.item(0))
    assert len(profile.maps) == 1
    assert sum(page.found.item(i).checkState() == Qt.CheckState.Checked for i in range(2)) == 1


def test_players_combines_ratings_bans_and_admins(window):
    store, page = window.engine.store, window.players
    store.set_elo("Rated#1", "a", 1700)
    store.ban("Bad#2", "afk")
    store.add_admin("rated#1")
    page.refresh()
    rows = {page.people.item(r, 0).text(): page.people.item(r, 4).text()
            for r in range(page.people.rowCount())}
    assert rows == {"Rated#1": "Admin", "Bad#2": "Banned: afk"}
    page.search.setText("New#33")
    assert page.ban.isEnabled() and page.admin.isEnabled()
    page._toggle_admin()
    assert store.is_admin("new#33") and page.admin.text() == "Remove admin"
    page.search.setText("new")
    assert page._person() in (None, "New#33")
    page.search.setText("bad")
    page.people.selectRow(0)
    page._toggle_ban()
    assert not store.bans()
