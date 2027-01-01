"""Regression tests for all audit fixes."""
from __future__ import annotations

import os
import sqlite3
import struct
import time
import zipfile
import zlib

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtNetwork import QNetworkRequest
from PySide6.QtWidgets import QApplication

from conftest import ME, w3g, w3i, w3x
from wc3host import app as app_mod
from wc3host import backup, balance, downloads, mapinfo, maps, protocol, replay, report, system, webui
from wc3host.bridge import Bridge
from wc3host.config import Config
from wc3host.engine import RETRY_KICK, Phase
from wc3host.protocol import Lobby
from wc3host.simulator import FakeGame
from wc3host.store import Store
from wc3host.trace import Trace
from wc3host.ui.details import GameDialog


# Commands & Unicode ------------------------------------------------------------------------
def test_unicode_digits_and_command_coverage(rig):
    r = rig(start_mode="manual", ratings=False)
    r.open(ME, "Alice#1", "Bob#2", None)
    # Must not crash on Unicode superscript digit
    r.chat(ME, ".stats ²")
    r.chat(ME, ".kick ²")
    r.chat(ME, ".swap ² 2")
    # Invalid offline bans refused, host tag refused
    r.event("UpdateUserInfo", user={"battleTag": ME})
    for bad in ("#", "a#", "#123", ME):
        r.chat(ME, f".ban {bad}")
    assert not r.store.bans()
    r.chat(ME, ".ban Gone#999 afk")
    assert r.store.ban_for("Gone#999")
    # Admin/host commands
    r.chat(ME, ".unban Gone")
    assert not r.store.bans()
    r.chat(ME, ".addadmin Alice")
    assert r.store.is_admin("Alice#1")
    r.chat(ME, ".deladmin Alice")
    assert not r.store.is_admin("Alice#1")
    r.chat(ME, ".close 4")
    r.chat(ME, ".open 4")
    assert r.sent("CloseSlot") == [{"slot": 3}] and r.sent("OpenSlot") == [{"slot": 3}]
    r.chat(ME, ".swap alice bob")
    r.chat(ME, ".status")
    r.chat(ME, ".pubs")
    assert r.engine.auto_start == "full"
    r.config.settings.ratings = True
    r.chat(ME, ".pub")
    assert r.engine.auto_balance and r.engine.auto_start is None
    r.wait(1)
    assert any("No player matches" in s for s in r.said())


# Backup recovery, WAL cleanup, virtual table rejection -------------------------------------
def test_backup_restores_over_corrupt_db_and_clears_sidecars(tmp_path):
    good_dir, bad_dir = tmp_path / "good", tmp_path / "bad"
    Config(good_dir).save()
    s = Store(good_dir / "host.sqlite3")
    s.ban("Bad#1", "test")
    s.close()
    zip_path = tmp_path / "backup.zip"
    backup.save(good_dir, zip_path)

    bad_dir.mkdir()
    (bad_dir / "config.json").write_text('{"settings": {}, "profiles": {}}', "utf-8")
    (bad_dir / "host.sqlite3").write_bytes(b"corrupted garbage database bytes")
    for suffix in ("-wal", "-shm", "-journal"):
        (bad_dir / ("host.sqlite3" + suffix)).write_bytes(b"stale")
    backup.prepare(zip_path, bad_dir)
    msg = backup.apply_pending(bad_dir)
    assert msg is not None and msg.startswith("The backup is restored.")
    for suffix in ("-wal", "-shm", "-journal"):
        assert not (bad_dir / ("host.sqlite3" + suffix)).exists()
    restored = Store(bad_dir / "host.sqlite3")
    assert restored.ban_for("Bad#1")
    restored.close()
    assert list(bad_dir.glob("before-restore-*.zip"))


def test_backup_rejects_virtual_table_and_checks_retail(tmp_path):
    folder = tmp_path / "b"
    folder.mkdir()
    db_path = tmp_path / "vt.sqlite3"
    db = sqlite3.connect(db_path)
    for t in backup.TABLES:
        db.execute(f"CREATE TABLE {t}(a)")
    db.execute("CREATE VIRTUAL TABLE evil USING fts5(x)")
    db.commit()
    db.close()
    bad_zip = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("config.json", '{"settings": {}, "profiles": {}}')
        zf.writestr("host.sqlite3", db_path.read_bytes())
    with pytest.raises(ValueError, match="not a backup"):
        backup.prepare(bad_zip, folder)

    # _adapt clears install_dir lacking _retail_
    fake_install = tmp_path / "wc3"
    fake_install.mkdir()
    cfg = tmp_path / "config.json"
    cfg.write_text(f'{{"settings": {{"install_dir": "{str(fake_install).replace(chr(92), chr(92)*2)}"}}, "profiles": {{}}}}')
    backup._adapt(cfg, "")
    assert '"install_dir": ""' in cfg.read_text("utf-8")


# Protocol, Config, Maps, Downloads, Balance ------------------------------------------------
def test_protocol_config_maps_downloads_balance(tmp_path):
    # bool is not int in _int
    assert protocol._int(True, 5) == 5
    lob = Lobby.parse({"privateGame": True, "teamData": {"teams": [{"team": True, "name": "Bad"}]},
                       "players": [{"slot": 0, "slotStatus": 2, "slotType": 0, "team": 0,
                                    "name": "Me#1", "isSelf": True, "handicap": True}]})
    assert lob.private is True and lob.team_names == {} and lob.slots[0].handicap == 100
    # split_utf8 never loops forever with tiny limit
    assert protocol.split_utf8("hello 😀 world", 2) == [] or len(protocol.split_utf8("hello 😀 world", 2)) > 0
    assert protocol.split_utf8("hello", 0) == []

    # Config sanitizes lists, ints, and enums
    c = Config(tmp_path)
    c.path.write_text(
        '{"settings": {"favourites": ["ok.w3x", 123], "min_game_minutes": 999, "window_width": 10},'
        ' "profiles": {"Default": {"maps": ["a.w3x", null], "speed": 99, "start_mode": "bogus", "counter": -5}}}'
    )
    c2 = Config(tmp_path)
    assert c2.settings.favourites == ["ok.w3x"] and c2.settings.min_game_minutes == 120
    assert c2.settings.window_width == 640
    assert c2.profile.maps == ["a.w3x"] and c2.profile.speed == 2
    assert c2.profile.start_mode == "full" and c2.profile.counter == 1

    # Map version normalization and duplicate browser suffix
    assert maps.version("Arena 2.0") == maps.version("Arena 2.0.0")
    assert maps.newest("Arena 2.0", ["Arena 2.0.0"]) is None
    assert maps.rating_group("Fun 1.0 (1).w3x") == maps.rating_group("Fun 1.0.w3x")

    # Downloads sanitize Windows reserved device names and enforce zip budget
    assert downloads._safe_name("CON.w3x") == "_CON.w3x"
    assert downloads._safe_name("lpt1.w3m") == "_lpt1.w3m"
    assert downloads._safe_name("bad.. .w3x") == "bad.w3x"
    good = w3x({"war3map.w3i": w3i(31)})
    zpath = tmp_path / "reserved.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("CON.w3x", good)
    mine = tmp_path / "Maps"
    mine.mkdir()
    assert [p.name for p in downloads.add_all(zpath, mine)] == ["_CON.w3x"]

    # Balance next_step skips "move" for locked non-host players
    locked_lobby = Lobby.parse({"players": [
        {"slot": 0, "slotStatus": 2, "slotType": 0, "team": 0, "name": "me", "isSelf": True, "teamChangeEnabled": False},
        {"slot": 1, "slotStatus": 2, "slotType": 0, "team": 0, "name": "a", "teamChangeEnabled": False},
        {"slot": 2, "slotStatus": 2, "slotType": 0, "team": 1, "name": "b", "teamChangeEnabled": False},
        {"slot": 3, "slotStatus": 0, "slotType": 0, "team": 1},
    ]})
    step = balance.next_step(locked_lobby, {"me": 0, "a": 1, "b": 0})
    assert step == ("swap", "a", "b")


# Replay bounds, closest saved replay, W3MMD unescaped spaces -------------------------------
def test_replay_bounds_closest_and_unescaped_spaces(tmp_path):
    # Forged huge `plain` in block header must not OOM; raises ValueError
    raw_block = zlib.compressobj().compress(b"x" * 100) + zlib.compressobj().flush(zlib.Z_SYNC_FLUSH)
    head = replay.MAGIC + struct.pack("<5I", 0x44, 0, 1, 100, 1) + b"PX3W" + struct.pack("<I", 10200)
    forged = head.ljust(0x44, b"\0") + struct.pack("<III", len(raw_block), 0xFFFFFFFF, 0) + raw_block
    with pytest.raises(ValueError):
        replay.parse(forged)

    # W3MMD unescaped spaces inside quotes + case-insensitive player lookup
    msgs = ["init pid 0 a#1", 'VarP 0 Hero = "Dark Ranger"']
    parsed = replay.parse(w3g(messages=msgs))
    assert parsed.stats["A#1"]["Hero"] == "Dark Ranger"

    # Closest saved replay by mtime
    folder = tmp_path / "1" / "Replays" / "Autosaved" / "Multiplayer"
    folder.mkdir(parents=True)
    early = folder / "early.w3g"
    late = folder / "late.w3g"
    early.write_bytes(w3g("Dup", messages=["init pid 0 A#1", 'VarP 0 Tag = "early"']))
    late.write_bytes(w3g("Dup", messages=["init pid 0 A#1", 'VarP 0 Tag = "late"']))
    os.utime(early, (1500, 1500))
    os.utime(late, (2500, 2500))
    picked = replay.find_saved(tmp_path, "Dup", {"a#1"}, since=1000, duration=1400)
    assert picked.stats["A#1"]["Tag"] == "late"


# Engine fixes ------------------------------------------------------------------------------
def test_engine_fixes(rig):
    # Non-host lobby: cancel_auto must not send LobbyCancel
    r = rig(start_mode="manual")
    r.engine.connected()
    r.roster("HostOther#1", ME, None, None, host=False)
    r.event("LobbyCountdown", details={"countdownActive": True})
    assert r.engine.phase is Phase.STARTING
    r.out.clear()
    r.engine.cancel_auto()
    assert not r.sent("LobbyCancel")

    # self_name learned from lobby.me.name without UpdateUserInfo
    assert r.engine.self_name == ME

    # Host self-move via slot_command("SetTeam") allowed; OpenSlot on self blocked
    r = rig(start_mode="manual", rehost=False)
    r.open(ME, None, None, None)
    assert r.engine.slot_command("SetTeam", 0, team=1)
    assert r.sent("SetTeam") == [{"slot": 0, "team": 1}]
    assert not r.engine.slot_command("OpenSlot", 0)

    # Kick waits for fresh roster before firing (no race with 250ms tick), retries after RETRY_KICK
    r.roster(ME, "Alice#1", None, None)
    r.out.clear()
    assert r.engine.kick("Alice#1", "test")
    r.wait(1.0)
    assert not r.sent("KickPlayerFromGameLobby")
    r.roster(ME, "Alice#1", None, None)
    assert r.sent("KickPlayerFromGameLobby") == [{"slot": 1}]
    r.wait(RETRY_KICK + 0.5)
    assert len(r.sent("KickPlayerFromGameLobby")) == 2

    # MENU_SCREENS clears stuck Phase.LOBBY
    r.screen("MAIN_MENU")
    assert r.engine.phase is Phase.IDLE

    # Reconnecting to an already-populated lobby doesn't welcome seated players
    r = rig(welcome="Hi {name}!", start_mode="manual")
    r.engine.connected()
    r.roster(ME, "AlreadyHere#1", None, None)
    r.wait(3)
    assert r.said() == []

    # Empty lobby_name falls back to map title
    r = rig(lobby_name="", start_mode="manual")
    r.engine.connected()
    r.engine.start_hosting()
    r.wait(0.5)
    r.event("GameList", games=[{"region": "eu"}])
    assert r.sent("CreateLobby")[0]["gameName"] == "Test TD 1.0"

    # replay_read respects provenance and never auto-applies when fresh=False
    r = rig(rehost=False)
    r.config.settings.auto_apply_results = True
    gid = r.store.start_game(
        "L", "m", "test td", {0: ["A#1", "B#1"], 1: ["C#1", "D#1"]}, {0: "W", 1: "E"}, "test td"
    )
    r.store.end_game(gid, 900, False)
    rep = replay.parse(w3g(leaves=[(3, 900, 8), (4, 900, 8)]))
    r.engine.replay_read(gid, rep, fresh=False)
    assert r.store.game(gid).status == "pending" and r.store.game(gid).suggested == 0


# Store fixes -------------------------------------------------------------------------------
def test_store_set_details_same_group_and_rpartition():
    s = Store(":memory:")
    g1 = s.start_game("L1", "m", "my · map", {0: ["A#1"], 1: ["B#1"]}, {0: "W", 1: "E"}, "my · map")
    s.end_game(g1, 900, False)
    s.rate(g1, 0)
    before = s.rating("A#1", "my · map").elo
    g2 = s.start_game("L2", "m", "my · map", {0: ["A#1"], 1: ["B#1"]}, {0: "W", 1: "E"}, "my · map")
    s.end_game(g2, 900, False)
    s.rate(g2, 1)
    after_g2 = s.rating("A#1", "my · map").elo
    # Same group: set_details must NOT undo/re-rate g1
    s.set_details(g1, "", {"A#1": {"x": 1.0}}, "my · map")
    assert s.rating("A#1", "my · map").elo == after_g2 and after_g2 < before
    # Missing game id does not raise
    s.set_details(9999, "", {}, "g")
    # rpartition handles " · " inside map name
    assert s.rating("A#1", "my · map · ranked").elo == after_g2
    # Batch import_bans
    assert s.import_bans("a#1 bad\nb#2 worse\nbareword\n") == 2
    assert s.exact_ban("A#1") is not None and s.exact_ban("a#9") is None
    # learned_winner ignores 1000+ games from other maps
    for i in range(6):
        gid = s.start_game(f"B{i}", "m", "target", {0: ["A#1", "B#1"], 1: ["C#1", "D#1"]}, {}, "target")
        s.end_game(gid, 900, False)
        loser = i % 2
        stats = {n: {"Flag": 1.0} if (n in ("A#1", "B#1")) == (loser == 0) else {} for n in ("A#1", "B#1", "C#1", "D#1")}
        s.set_details(gid, "", stats, "target")
        s.rate(gid, 1 - loser)
    for i in range(1005):
        gid = s.start_game(f"O{i}", "o", "other", {0: ["A#1"], 1: ["B#1"]}, {}, "other")
        s.end_game(gid, 900, False)
    test_g = s.start_game("T", "m", "target", {0: ["A#1", "B#1"], 1: ["C#1", "D#1"]}, {}, "target")
    s.end_game(test_g, 900, False)
    s.set_details(test_g, "", {"A#1": {"Flag": 1.0}}, "target")
    assert s.learned_winner(test_g) == (1, "Flag")
    s.close()


# Bridge hijack & Trace rotation & Report ID scrubbing --------------------------------------
def test_bridge_blocks_hijack_and_invalid_port():
    app = QApplication.instance() or QApplication([])
    bridge = Bridge(port=0)
    problems = []
    bridge.problem.connect(problems.append)
    game = FakeGame(bridge.port)
    end = time.monotonic() + 5
    while time.monotonic() < end and not bridge._live:
        app.processEvents()
        time.sleep(0.005)
    assert bridge._live
    # Another local page tries to hijack the live session
    from PySide6.QtWebSockets import QWebSocket
    attacker = QWebSocket("http://127.0.0.1:1234")
    attacker.connected.connect(lambda: attacker.sendTextMessage(
        '{"type":"hello","url":"ws://127.0.0.1:9999/webui-socket/999999999"}'))
    attacker.open(QNetworkRequest(QUrl(f"ws://127.0.0.1:{bridge.port}")))
    end = time.monotonic() + 1
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)
    assert bridge._live and bridge._url.endswith("1234567890123")
    attacker.close()
    # Invalid port rejected
    bridge._hello(game._page, '{"url":"ws://127.0.0.1:99999/webui-socket/12345"}')
    assert problems
    bridge.close()


def test_trace_rotation_and_report_id_scrubbing(tmp_path):
    log = tmp_path / "game.log"
    t1 = Trace(log)
    t1.note("first session")
    t1.close()
    t2 = Trace(log)
    t2.note("second session")
    t2.close()
    assert "first session" in (tmp_path / "game.prev.log").read_text("utf-8")
    assert "second session" in log.read_text("utf-8")
    # Numeric ID scrubbing
    cleaned = report.anonymous('20:00:00 < GameLobbySetup {"accountId": 987654321, "id": 3, "width": 1280000}')
    assert '"accountId": 0' in cleaned and '"id": 3' in cleaned and '"width": 1280000' in cleaned


# UI fixes ----------------------------------------------------------------------------------
def test_ui_plaintext_menus_and_controls(window, tmp_path, monkeypatch):
    # PlainText escaping on untrusted labels
    assert window.latest.textFormat() == Qt.TextFormat.PlainText
    assert window.hosting.current.textFormat() == Qt.TextFormat.PlainText
    assert window.hosting.about.textFormat() == Qt.TextFormat.PlainText
    assert window.hosting.preview.textFormat() == Qt.TextFormat.PlainText

    # GameDialog header is PlainText and all stat columns resized
    store = window.engine.store
    gid = store.start_game("<b>L</b>", "m", "g", {0: ["A#1"], 1: ["B#1"]}, {0: "W", 1: "E"})
    store.set_details(gid, "M", {"A#1": {"Gold": 10, "Kills": 2}}, "g")
    dlg = GameDialog(store.game(gid), window)
    assert dlg.table.columnCount() == 3

    # Non-host lobby disables Cancel auto start
    window.engine.connected()
    window.engine.handle({"messageType": "GameLobbySetup", "payload": {
        "isHost": False, "lobbyName": "Other", "mapData": {"mapPath": "x.w3x"}, "players": [
            {"slot": 0, "slotStatus": 2, "slotType": 0, "team": 0, "name": "Host#1"},
            {"slot": 1, "slotStatus": 2, "slotType": 0, "team": 1, "name": "Me#1", "isSelf": True}]}})
    window.engine.handle({"messageType": "LobbyCountdown", "payload": {"details": {"countdownActive": True}}})
    window.refresh()
    assert not window.lobby.cancel.isEnabled()

    # Lobby _move_player resolves by name even if slot indices shifted
    sent = []

    def _record_send(m, p):
        sent.append((m, p))
    window.engine._send = _record_send
    window.engine.handle({"messageType": "SetGlueScreen", "payload": {"screen": "MAIN_MENU"}})
    window.engine.handle({"messageType": "GameLobbySetup", "payload": {
        "isHost": True, "lobbyName": "Mine", "mapData": {"mapPath": "x.w3x"}, "players": [
            {"slot": 0, "slotStatus": 2, "slotType": 0, "team": 0, "name": "Me#1", "isSelf": True},
            {"slot": 1, "slotStatus": 0, "slotType": 0, "team": 1}]}})
    window.lobby._move_player("Me#1", 1)
    assert sent[0] == ("SetTeam", {"slot": 0, "team": 1})

    # Settings install rollback when allow_local_files fails
    install_dir = tmp_path / "wc3"
    (install_dir / "_retail_" / "webui").mkdir(parents=True)
    window.settings.config.settings.install_dir = str(install_dir)
    monkeypatch.setattr(system, "allow_local_files", lambda: (_ for _ in ()).throw(OSError("denied")))
    monkeypatch.setattr("wc3host.ui.settings.QMessageBox.warning", lambda *_a: None)
    window.settings.install()
    assert not webui.is_installed(install_dir)

    # PlayersPage search matches notes and handles OSError on export
    store.set_note("NoteGuy#9", "great support")
    window.players.refresh()
    window.players.search.setText("support")
    assert window.players.people.rowCount() == 1
    monkeypatch.setattr("wc3host.ui.players.QFileDialog.getSaveFileName", lambda *_a: (str(tmp_path / "no_dir" / "b.txt"), ""))
    warnings = []
    monkeypatch.setattr("wc3host.ui.players.QMessageBox.warning", lambda *a: warnings.append(a[2]))
    window.players._export()
    assert warnings

    # BrowsePage queues simultaneous downloads
    got = tmp_path / "got"
    got.mkdir()
    p1, p2 = got / "one.w3x", got / "two.w3x"
    p1.write_bytes(w3x({"war3map.w3i": w3i(31)}))
    p2.write_bytes(w3x({"war3map.w3i": w3i(31)}))
    window.browse.watcher = downloads.Watcher(got)
    window.browse.watcher.folder = got
    window.browse._queue.extend([p1, p2])
    window.browse._next_ready()
    assert window.browse._ready == p1
    window.browse._dismiss()
    assert window.browse._ready == p2

    # app.run handles corrupt sqlite database gracefully
    bad = tmp_path / "corrupt_app"
    bad.mkdir()
    (bad / "host.sqlite3").write_bytes(b"not a db")
    criticals = []
    monkeypatch.setattr(app_mod.QMessageBox, "critical", lambda *a: criticals.append(a[2]))
    assert app_mod.run(QApplication.instance(), bad, demo=True) == 1
    assert criticals and "database" in criticals[0]

    # mapinfo cache updates when size/title changes
    mp = tmp_path / "cached.w3x"
    mp.write_bytes(w3x({"war3map.w3i": w3i(31)}, title="V1", players=4))
    assert mapinfo.cached(mp).title == "V1"
    mp.write_bytes(w3x({"war3map.w3i": w3i(31)}, title="V2", players=6) + b"x")
    assert mapinfo.cached(mp).title == "V2"


# Pre-1.1.0 release additions ---------------------------------------------------------------
def test_close_confirmation_when_hosting(window, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    window.demo = False
    window.engine.hosting = True
    try:
        monkeypatch.setattr(QMessageBox, "question", lambda *_a: QMessageBox.StandardButton.No)
        assert not window.close()
        assert not window._closing
        monkeypatch.setattr(QMessageBox, "question", lambda *_a: QMessageBox.StandardButton.Yes)
        assert window.close()
        assert window._closing
    finally:
        window.demo = True


def test_settings_open_data_folder_and_prev_log_fallback(window, tmp_path, monkeypatch):
    from PySide6.QtCore import QUrl
    from wc3host.ui import settings
    opened = []
    window.settings.open = opened.append
    window.settings._open_data_folder()
    assert opened == [QUrl.fromLocalFile(str(tmp_path)).toString()]

    (tmp_path / "game.log").write_text("20:00:00 connected\n", "utf-8")
    (tmp_path / "game.prev.log").write_text('20:00:00 < GameLobbySetup {"name": "OldPlayer#1"}\n', "utf-8")
    out = tmp_path / "exported.txt"
    monkeypatch.setattr(settings.QFileDialog, "getSaveFileName", lambda *_a: (str(out), ""))
    window.settings._save_log()
    text = out.read_text("utf-8")
    assert "Name 1" in text and "OldPlayer#1" not in text


def test_single_instance_activation():
    from PySide6.QtNetwork import QLocalServer
    app = QApplication.instance() or QApplication([])
    key = f"WC3HostTool-Test-{os.getpid()}-{time.monotonic_ns()}"
    QLocalServer.removeServer(key)
    server = QLocalServer()
    assert server.listen(key)
    seen = []

    def _on_conn():
        while server.hasPendingConnections():
            peer = server.nextPendingConnection()
            if peer is not None:
                peer.close()
                peer.deleteLater()
            seen.append(True)
    server.newConnection.connect(_on_conn)
    assert app_mod.activate_existing(key)
    end = time.monotonic() + 2.0
    while time.monotonic() < end and not seen:
        app.processEvents()
        time.sleep(0.005)
    assert seen == [True]
    server.close()
    assert not app_mod.activate_existing(key)


def test_lobby_name_truncation_warning(window):
    page, profile = window.hosting, window.hosting.config.profile
    profile.lobby_name = "Short #{n}"
    profile.counter = 1
    page._derived()
    assert "shortened" not in page.preview.text()
    profile.lobby_name = "A" * 40 + " #{n}"
    page._derived()
    assert "shortened to 31 bytes" in page.preview.text()
