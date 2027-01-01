"""Map files, versions, settings per map, game modes and statistics."""
import os
import struct

import pytest

from test_engine import ME, rig  # noqa: F401
from test_extras import INIT, w3g
from test_ui import window  # noqa: F401
from wc3host import mapinfo, maps, mpq, online, replay
from wc3host.config import Config, Profile
from wc3host.protocol import Lobby
from wc3host.store import Store
from wc3host.ui.details import GameDialog, stat_table


def encrypt(data, key):
    b, out = 0xEEEEEEEE, []
    for plain in struct.unpack(f"<{len(data) // 4}I", data):
        b = (b + mpq._CRYPT[0x400 + (key & 0xFF)]) & 0xFFFFFFFF
        out.append(plain ^ (key + b) & 0xFFFFFFFF)
        key = (((~key << 21) + 0x11111111) | (key >> 11)) & 0xFFFFFFFF
        b = (plain + b + (b << 5) + 3) & 0xFFFFFFFF
    return struct.pack(f"<{len(out)}I", *out)


def w3x(files, title="Header", players=4):
    """A map: the 512-byte header, then an archive with uncompressed files."""
    body, blocks, hashes = b"", b"", [b"\xff" * 16] * 8
    for i, (name, data) in enumerate(files.items()):
        blocks += struct.pack("<4I", 32 + len(body), len(data), len(data), 0x80000000)
        body += data
        at = mpq._hash(name, 0) % 8
        while hashes[at] != b"\xff" * 16:
            at = (at + 1) % 8
        hashes[at] = struct.pack("<4I", mpq._hash(name, 1), mpq._hash(name, 2), 0, i)
    table = encrypt(b"".join(hashes), mpq._hash("(hash table)", 3))
    tail = encrypt(blocks, mpq._hash("(block table)", 3))
    end = 32 + len(body)
    head = b"MPQ\x1a" + struct.pack("<IIHHIIII", 32, end + len(table) + len(tail), 0, 3, end,
                                   end + len(table), 8, len(files))
    front = b"HM3W\0\0\0\0" + title.encode() + b"\0" + struct.pack("<II", 0, players)
    return front.ljust(512, b"\0") + head + body + table + tail


def w3i(version, teams=(("TRIGSTR_007", 0b0101), ("East", 0b1010))):
    data = struct.pack("<3I", version, 1, 1) + (bytes(16) if version >= 28 else b"")
    data += b"TRIGSTR_001\0Some|cffff0000one|r\0\0\0" + bytes(56) + struct.pack("<I", 0x40) + b"Z"
    data += b"\xff" * 4 + b"Loading.mdx\0\0\0\0" + bytes(70)
    data += struct.pack("<I", 4)
    for n in range(4):
        data += struct.pack("<4I", n, 1, 1, 0) + b"P\0" + (bytes(4) if version >= 39 else b"")
        data += struct.pack("<2f", 100.0 * n, -64) + bytes(16 if version >= 31 else 8)
    data += struct.pack("<I", len(teams))
    for name, members in teams:
        data += struct.pack("<2I", 3, members) + name.encode() + b"\0"
    return data + bytes(20)


STRINGS = b"\xef\xbb\xbfSTRING 1\r\n{\r\nMy Map 2.0\r\n}\r\n\r\nSTRING 7\r\n// note\r\n{\r\nWest\r\n}\r\n"


@pytest.mark.parametrize("version", [25, 28, 31, 33, 39])
def test_reads_teams_from_every_map_version(tmp_path, version):
    path = tmp_path / "m.w3x"
    path.write_bytes(w3x({"war3map.w3i": w3i(version), "war3map.wts": STRINGS}))
    info = mapinfo.read(path)
    assert info == mapinfo.MapInfo("My Map 2.0", "Someone", 4, (("West", 2), ("East", 2)))
    assert info.layout == "2v2"


def test_damaged_and_protected_maps_fall_back_to_the_header(tmp_path):
    good = w3x({"war3map.w3i": w3i(31)})
    path = tmp_path / "m.w3x"
    for raw in (w3x({}), good[:700], good[:520], w3x({"war3map.w3i": b"\x1f\0\0\0"})):
        path.write_bytes(raw)
        assert mapinfo.read(path) == mapinfo.MapInfo("Header", "", 4)
    path.write_bytes(b"")
    assert mapinfo.read(path) == mapinfo.MapInfo() == mapinfo.read(tmp_path / "none.w3x")


def test_team_names_from_the_map_are_used_when_the_game_sends_none():
    raw = {"teamData": {"teams": [{"team": 0, "name": "Team 1"}, {"team": 1, "name": "Real"}]}}
    from dataclasses import replace
    lobby = replace(Lobby.parse(raw), map_teams=("West", "East", ""))
    assert [lobby.team_label(t) for t in range(4)] == ["West", "Real", "Team 3", "Team 4"]


@pytest.mark.parametrize("old,new", [
    ("Direct Strike 6.5.13f", "Direct Strike 6.5.14"), ("Direct_Strike_6.4a", "Direct Strike 6.4.1"),
    ("Direct Strike 6.5.13", "Direct Strike 6.5.13f"), ("Legion_TD_11.3a_TeamOZE", "Legion TD 11.3b TeamOZE"),
    ("Map v9", "Map v10")])
def test_newer_versions(old, new):
    assert maps.newest(old, [old, new]) == new
    assert maps.newest(new, [old, new]) is None


def test_other_maps_and_silly_numbers_are_not_updates():
    assert maps.newest("Direct Strike 6.5.14", [
        "Direct Strike Commander 6.9.9", "Direct Strike 99.9", "Direct Strike", "Other 6.6.0"]) is None
    assert maps.newest("No Version", ["No Version 2.0"]) is None


def test_online_list():
    assert online.map_names(b'{"body":[{"map":"A 1.0.w3x"},{"map":"A 1.0.w3x"},{"map":3},{"map":"x.exe"},7]}') \
        == ["A 1.0.w3x"]
    for raw in (b"", b"[]", b"<html>", b'{"body":{}}', b"\xff\xfe"):
        with pytest.raises(ValueError):
            online.map_names(raw)


def test_each_map_keeps_its_settings(tmp_path):
    config = Config(tmp_path)
    p = config.profile
    p.lobby_name = "Mixed fun"
    assert not config.choose(["C:/Direct Strike 6.5.13.w3x"])  # first map keeps what was typed
    p.counter, p.observers = 7, 2
    assert config.choose(["C:/Legion TD 11.0.w3x"], players=8)
    assert (p.lobby_name, p.counter, p.start_players, p.observers) == (Profile().lobby_name, 1, 8, 2)
    p.lobby_name = "TD night"
    config.save()
    config = Config(tmp_path)
    p = config.profile
    assert config.choose(["C:/Direct Strike 6.5.14.w3x"])  # another version, same settings
    assert (p.lobby_name, p.counter) == ("Mixed fun", 7) and p.maps == ["C:/Direct Strike 6.5.14.w3x"]
    config.choose([])
    config.choose(["C:/Legion TD 11.3.w3x"])
    assert p.lobby_name == "TD night"


STATS = [*INIT, r'VarP 0 Game\ Mode\ Round\ 1 = "Mixed"', r'VarP 1 Game\ Mode\ Round\ 1 = "Mixed"',
         r'VarP 0 Hero\ 1 = "Far\ Seer"', r"VarP 0 Hero\ 1\ Level = 2", r"VarP 0 Hero\ 1\ Level = 5",
         r'VarP 0 Hero\ 2 = "Lich"', "VarP 0 Gold += 2", "VarP 0 Gold += 3", "VarP 0 Gold -= 1",
         r"VarP 0 Card\ 1 = 1747988528", r"VarP 0 U1747988550\ C += 1", "VarP 0 bad = x"]


def test_statistics_and_mode():
    r = replay.parse(w3g(messages=STATS))
    assert r.mode == "Mixed"
    assert r.stats["A#1"] == {"Game Mode Round 1": "Mixed", "Hero 1": "Far Seer", "Hero 1 Level": 5,
                              "Hero 2": "Lich", "Gold": 4}
    columns, cells = stat_table(r.stats)
    assert columns == ["Hero", "Gold"] and cells["A#1"] == ["Far Seer 5, Lich", "4"]
    assert replay.parse(w3g(messages=[*INIT, 'VarP 0 Mode = "A"', 'VarP 1 Mode = "B"'])).mode == ""


TEAMS = {0: ["A#1", "B#1"], 1: ["C#1", "D#1"]}


def test_modes_have_their_own_ratings(rig):
    r = rig()
    r.open(ME)
    assert r.engine.group == "test td"
    r.store.set_elo("A#1", "test td", 1700)
    game = r.store.start_game("L", "m", "test td", TEAMS, {}, "test td")
    r.store.end_game(game, 900, False)
    r.store.rate(game, 0)
    r.engine.replay_read(game, replay.parse(w3g(messages=STATS)))
    assert r.engine.group == "test td · mixed"
    # the result moved along, and began from the rating for the map
    assert r.store.rating("A#1", "test td").elo == pytest.approx(1700)
    assert r.store.rating("A#1", "test td · mixed").elo > 1700
    assert r.store.rating("A#1", "test td · mixed").games == 1
    assert r.store.rating("A#1", "test td").games == 0
    r.config.settings.split_modes = False
    assert r.engine.group == "test td"


def test_a_winner_is_learned_only_from_enough_agreeing_results():
    store = Store(":memory:")

    def play(loser, winner=None):
        game = store.start_game("L", "m", "g", TEAMS, {})
        store.end_game(game, 900, False)
        store.set_details(game, "", {n: {"Tower Fell": 1.0, "Gold": 1.0} if n in TEAMS[loser]
                                     else {"Gold": 1.0} for t in TEAMS.values() for n in t}, "g")
        if winner is not None:
            store.rate(game, winner)
        return game
    for i in range(5):
        play(i % 2, 1 - i % 2)
    new = play(0)
    assert store.learned_winner(new) is None  # five are not enough
    play(1, 0)
    assert store.learned_winner(new) == (1, "Tower Fell")
    play(1, 1)
    assert store.learned_winner(new) is None  # one exception, no longer trusted


def test_a_learned_winner_is_never_applied_without_asking(rig):
    r = rig()
    r.config.settings.auto_apply_results = True
    game = r.store.start_game("L", "m", "g", TEAMS, {0: "One", 1: "Two"})
    r.store.end_game(game, 900, False)
    r.store.learned_winner = lambda _id: (1, "Tower Fell")
    r.engine.replay_read(game, replay.parse(w3g(messages=STATS)))
    assert (r.store.game(game).status, r.store.game(game).suggested) == ("pending", 1)


def test_earlier_games_are_completed_quietly(rig, tmp_path):
    r, asked = rig(), []
    r.engine.on_early_leavers = lambda *a: asked.append(a)
    game = r.store.start_game("L", "m", "g", TEAMS, {})
    r.store.end_game(game, 900, False)
    started = r.store.game(game).started
    folder = tmp_path / "1" / "Replays" / "Autosaved" / "Multiplayer"
    folder.mkdir(parents=True)
    (folder / "a.w3g").write_bytes(w3g(messages=STATS, leaves=[(2, 60, 13)]))
    os.utime(folder / "a.w3g", (started + 1300,) * 2)
    found = replay.find_saved(tmp_path, "L", {"a#1"}, started)
    assert found and replay.find_saved(tmp_path, "L", {"a#1"}, started + 2000) is None
    r.engine.replay_read(game, found, fresh=False)
    assert not asked and not r.log and r.store.history("B#1").left_early == 1
    assert r.store.game(game).mode == "Mixed"


def test_setup_shows_the_map_and_its_update(window, tmp_path):  # noqa: F811
    page, told = window.hosting, []
    page.news.connect(told.append)
    for name in ("Fun 1.0", "Fun 1.1"):
        (tmp_path / f"{name}.w3x").write_bytes(w3x({"war3map.w3i": w3i(39)}))
    old, new = str(tmp_path / "Fun 1.0.w3x"), str(tmp_path / "Fun 1.1.w3x")
    page._set_maps([old])
    assert page.about.text() == "2v2 · 4 players · by Someone" and "4 players" in page.start.itemText(0)
    assert page.update_row.isHidden()
    page.online_maps(["Fun 1.2.w3x"])
    assert "Fun 1.2" in page.newer.text() and page.switch.isHidden()
    page.online_maps([])
    page._scanned(maps.scan(tmp_path))
    assert not page.update_row.isHidden() and not page.switch.isHidden()
    page._scanned(maps.scan(tmp_path))
    page.switch.click()
    assert page.config.profile.maps == [new] and page.update_row.isHidden()
    assert told == ["Newer map version: Fun 1.2", "Newer map version: Fun 1.1"]


def test_game_details_window(window):  # noqa: F811
    store = window.engine.store
    game = store.start_game("L", "m", "g", TEAMS, {0: "One", 1: "Two"})
    store.end_game(game, 900, False)
    store.set_details(game, "Mixed", replay.parse(w3g(messages=STATS)).stats, "g")
    store.rate(game, 1)
    dialog = GameDialog(store.game(game), window)
    cells = [dialog.table.item(r, 0).text() for r in range(dialog.table.rowCount())]
    assert cells == ["One", "A#1", "B#1", "Two   won", "C#1", "D#1"]
    assert dialog.table.item(1, 1).text() == "Far Seer 5, Lich"
    store.set_details(game, "", {}, "g")
    GameDialog(store.game(game), window)


def test_favourite_maps(window, tmp_path):  # noqa: F811
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    for name in ("C 1.0", "C 1.1"):
        (tmp_path / f"{name}.w3x").write_bytes(b"")
    page = window.hosting
    window.show()
    page._scanned(maps.scan(tmp_path))

    def titles():
        return [page.found.item(i).text() for i in range(page.found.count())]

    def click(row, method=QTest.mouseClick):
        box = page.found.visualItemRect(page.found.item(row))
        method(page.found.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
               QPoint(box.right() - 8, box.center().y()))
    assert titles() == ["A", "B", "C 1.0", "C 1.1"]
    click(2)
    assert titles() == ["C 1.0", "A", "B", "C 1.1"] and not page.config.profile.maps
    page._set_maps([str(tmp_path / "B.w3x")])
    assert titles() == ["B", "C 1.0", "A", "C 1.1"]
    page.only_stars.setChecked(True)
    assert titles() == ["C 1.0"]
    assert Config(tmp_path).settings.favourites == [str(tmp_path / "C 1.0.w3x")]
    page._set_maps([str(tmp_path / "C 1.0.w3x")])
    page.switch.click()  # the star follows to the new version
    assert titles() == ["C 1.1"]
    click(0, QTest.mouseDClick)
    assert titles() == [] and page.config.profile.maps == [str(tmp_path / "C 1.1.w3x")]
