import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QCheckBox

from wc3host.config import Config
from wc3host.engine import Engine
from wc3host.store import Store
from wc3host.ui.leavers import LeaverDialog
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
    assert [window.tabs.tabText(i) for i in range(window.tabs.count())] == [
        "Host", "Find maps", "Players", "Settings"]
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
    window.engine.config.settings.ratings = True
    store, page = window.engine.store, window.players
    store.set_elo("Rated#1", "a", 1700)
    store.ban("Bad#2", "afk")
    store.add_admin("rated#1")
    page.refresh()
    rows = {page.people.item(r, 0).text(): page.people.item(r, 6).text()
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


def test_lobby_is_grouped_by_named_and_coloured_teams(window):
    window.engine.connected()
    window.engine.config.settings.ratings = True
    window.engine.store.set_elo("A#1", "x", 1700)
    people = [("Me#1", 0), (None, 1), ("A#1", 0), ("B#1", 1), ("C#1", 24)]
    window.engine.handle({"messageType": "GameLobbySetup", "payload": {
        "isHost": True, "lobbyName": "L", "mapData": {"mapPath": "x.w3x"},
        "teamData": {"teams": [{"team": 0, "name": "|cffff0000Horde|r"}, {"team": 1, "name": "TRIGSTR_004"}]},
        "players": [{"slot": i, "slotStatus": 2 if n else 0, "slotType": 0, "team": t, "name": n or "",
                     "isSelf": i == 0} for i, (n, t) in enumerate(people)]}})
    window.refresh()
    table = window.lobby.table
    first = [table.item(r, 0).text() for r in range(table.rowCount())]
    assert first == ["Horde   2/2   average rating 1600", "1", "3",
                     "Team 2   1/2   average rating 1500", "2", "4", "Observers", "5"]
    assert table.columnSpan(0, 0) == table.columnCount() and table.columnSpan(1, 0) == 1
    colour = lambda r: table.item(r, 0).foreground().color().name()
    assert colour(0) == colour(1) != colour(3)
    assert not table.item(0, 0).flags() & Qt.ItemFlag.ItemIsSelectable
    window.engine.handle({"messageType": "MultiplayerGameLeave", "payload": {}})
    window.refresh()
    assert table.rowCount() == 0


def test_compact_window_and_back(window):
    window.engine.connected()
    lobby(window)
    window._toggle_compact()
    assert window.lobby.side.isHidden() and window.tabs.tabBar().isHidden()
    assert window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    window._toggle_compact()
    assert not window.lobby.side.isHidden() and not window.tabs.tabBar().isHidden()
    assert not window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert window.stage.currentWidget() is window.lobby


def test_leavers_are_banned_only_after_a_yes(window):
    from wc3host.replay import Leave
    leaves = [Leave("First#1", 300, 1, 13), Leave("Second#2", 420, 1, 13)]
    store = window.engine.store
    window._ask_about_leavers(leaves, 1200)
    dialog = window.findChildren(LeaverDialog)[-1]
    assert not dialog.isModal() and [b.isChecked() for b in dialog.boxes] == [True, False]
    assert not dialog.ban.isDefault()
    dialog.reject()
    assert not store.bans()
    window._ask_about_leavers(leaves, 1200)
    window.findChildren(LeaverDialog)[-1].ban.click()
    assert [(b["name"], b["reason"]) for b in store.bans()] == [("First#1", "left early at 5:00 of 20:00")]


def test_ratings_are_opt_in(window):
    page, people, form = window.hosting, window.players.people, window.hosting.game_form
    settings = window.engine.config.settings
    assert settings.ratings is False

    def shown():
        window.refresh()
        return (not window.lobby.table.isColumnHidden(2), not window.lobby.balance.isHidden(),
                "average" in window.lobby.table.item(0, 0).text(), not people.isColumnHidden(1),
                not window.players.rating.isHidden(), not window.players.groups.isHidden(),
                form.isRowVisible(page.balance), not page.limits.isHidden(), "{elo}" in page.fields.text())
    window.engine.connected()
    lobby(window)
    assert not any(shown())
    box = next(b for b in window.settings.findChildren(QCheckBox) if b.text().startswith("Rate players"))
    box.setChecked(True)
    assert all(shown()) and Config(window.engine.config.path.parent).settings.ratings
    box.setChecked(False)
    assert not any(shown())
    window._toggle_compact()
    window._toggle_compact()
    assert window.lobby.balance.isHidden()


def test_the_dot_is_green_as_soon_as_the_game_is_connected(window):
    assert "#c25b56" in window.dot.styleSheet()
    window.engine.connected()
    window.refresh()
    assert window.status.text() == "Connected" and "#69b36b" in window.dot.styleSheet()


def test_lobbies_can_be_numbered_with_one_click(window):
    page, p = window.hosting, window.hosting.config.profile
    p.lobby_name, p.counter = "Direct Strike ♡ Mixed", 7
    page.load()
    assert not page.number.isChecked() and page.next_number.isHidden()
    page.number.setChecked(True)
    assert p.counter == 1 and page.preview.text().endswith("Direct Strike ♡ Mixed #1")
    page.next_number.setValue(2)
    assert p.counter == 2 and page.preview.text().endswith("Mixed #2")
    p.counter = 3  # as the engine does after opening a lobby
    page.refresh_counter()
    assert page.preview.text().endswith("Mixed #3") and page.next_number.value() == 3
    page.number.setChecked(False)
    assert p.lobby_name == "Direct Strike ♡ Mixed" and page.next_number.isHidden()


def test_the_icon_file_matches_the_drawn_icon(window):
    from pathlib import Path
    from PySide6.QtGui import QImage
    from wc3host.ui import icon
    data = (Path(__file__).parent.parent / "assets" / "icon.ico").read_bytes()
    assert data[:6] == bytes((0, 0, 1, 0, len(icon.SIZES), 0))
    for i, size in enumerate(icon.SIZES):
        length, at = (int.from_bytes(data[6 + 16 * i + n:][:4], "little") for n in (8, 12))
        picture = QImage.fromData(data[at:at + length], "PNG")
        drawn = icon.draw(size)
        assert picture.size() == drawn.size()
        # processors round colours slightly differently
        pairs = zip(bytes(picture.convertToFormat(drawn.format()).constBits()), bytes(drawn.constBits()))
        assert sum(abs(a - b) > 8 for a, b in pairs) <= size * size * 4 // 100
        assert picture.pixelColor(0, 0).alpha() == 0
    assert not window.windowIcon().isNull()
