import json
import sqlite3
import zipfile

import pytest

from test_maps import w3i, w3x
from test_ui import window  # noqa: F401
from wc3host import backup, downloads, report
from wc3host.config import Config
from wc3host.store import Store


def data(folder, banned, **settings):
    config, store = Config(folder), Store(folder / "host.sqlite3")
    for name, value in settings.items():
        setattr(config.settings, name, value)
    config.save()
    store.ban(banned)
    store.set_note("Jaina#1", "nice")
    return config, store


def test_a_backup_moves_to_another_pc(tmp_path):
    old, new, maps = tmp_path / "old", tmp_path / "new", tmp_path / "new maps"
    maps.mkdir()
    gone = r"C:\Users\before\Maps"
    config, store = data(old, "Bad#1", maps_dir=gone, install_dir=r"Q:\gone",
                         favourites=[gone + r"\Download\a.w3x", r"C:\else\b.w3x"])
    config.profile.maps = [gone + r"\a.w3x"]
    config.save()
    backup.save(old, tmp_path / "b.zip")  # while the database is open
    store.close()
    data(new, "Other#2")[1].close()
    backup.prepare(tmp_path / "b.zip", new)
    assert backup.apply_pending(new, str(maps)).startswith("The backup is restored.")
    after, store = Config(new), Store(new / "host.sqlite3")
    assert store.ban_for("Bad#1") and not store.ban_for("Other#2")
    assert after.settings.maps_dir == str(maps) and after.settings.install_dir == ""
    assert after.settings.favourites == [str(maps / "Download" / "a.w3x"), r"C:\else\b.w3x"]
    assert after.profile.maps == [str(maps / "a.w3x")]
    store.close()
    assert backup.apply_pending(new) is None  # only once
    kept = next(new.glob("before-restore-*.zip"))  # and it can be undone
    assert sorted(p.name for p in new.iterdir()) == sorted([kept.name, "config.json", "host.sqlite3"])
    backup.prepare(kept, new)
    backup.apply_pending(new)
    store = Store(new / "host.sqlite3")
    assert store.ban_for("Other#2")
    store.close()


def test_other_files_are_not_restored(tmp_path):
    mine = tmp_path / "mine"
    data(mine, "Bad#1")[1].close()
    before = {p.name: p.read_bytes() for p in mine.iterdir()}
    other = tmp_path / "x.sqlite3"
    db = sqlite3.connect(other)
    db.execute("CREATE TABLE t(a)")
    db.commit()
    db.close()
    good = json.dumps({"settings": {}, "profiles": {}})
    for files in ({}, {"config.json": good}, {"config.json": good, "host.sqlite3": b"no"},
                  {"config.json": good, "host.sqlite3": other.read_bytes()},
                  {"config.json": "[]", "host.sqlite3": before["host.sqlite3"]}):
        with zipfile.ZipFile(tmp_path / "x.zip", "w") as archive:
            for name, content in files.items():
                archive.writestr(name, content)
        with pytest.raises(ValueError, match="not a backup"):
            backup.prepare(tmp_path / "x.zip", mine)
    (mine / backup.PENDING).write_bytes(b"broken")
    assert "not restored" in backup.apply_pending(mine)
    assert {p.name: p.read_bytes() for p in mine.iterdir()} == before


def test_the_shared_log_names_nobody():
    log = "\n".join([
        '20:00:00 connected',
        r'20:00:01 > CreateLobby {"filename": "C:\\Users\\Secret\\Maps\\Fun 1.w3x", "gameName": "Secret game", "mapSpeed": 2}',
        '20:00:02 < GameLobbySetup {"isHost": true, "teamData": {"teams": [{"name": "Secret", "id": 1}]}, '
        '"players": [{"name": "Secret#1", "slot": 0, "playerRegion": "eu"}, {"name": "Sec\\"ret#2"}], '
        '"tags": ["Secret#1"], "Secret#3": 4, "mapName": "Fun"}',
        '20:00:03 < GameLobbySetup {"players": [{"name": "Secr',
        '20:00:04 < GameLobbySetup {"players": [{"name": "Secr\\',
        'Secret without a time', "20:00:05 Secret note"])
    text = report.anonymous(log)
    assert "ecr" not in text and "ret#" not in text
    assert '"filename": "Fun 1.w3x"' in text and '"mapName": "Fun"' in text and '"slot": 0' in text
    assert text.count('"Name 3"') == 2  # the same player keeps the same number
    assert len(text.splitlines()) == 6


def test_settings_offer_report_log_and_backup(window, tmp_path, monkeypatch):  # noqa: F811
    from wc3host.ui import settings
    page, opened, said = window.settings, [], []
    page.open = opened.append
    page.open(report.issue_url())
    assert opened[0].startswith("https://github.com/tibrusjer/wc3-host-tool/issues/new?body=")
    target = tmp_path / "out.zip"
    Store(tmp_path / "host.sqlite3").close()
    (tmp_path / "game.log").write_text('20:00:00 < X {"name": "Me#1"}\n', "utf-8")
    monkeypatch.setattr(settings.QFileDialog, "getSaveFileName", lambda *_a: (str(target), ""))
    monkeypatch.setattr(settings.QFileDialog, "getOpenFileName", lambda *_a: (str(target), ""))
    monkeypatch.setattr(settings.QMessageBox, "information", lambda *a: said.append(a[2]))
    page._save_backup()
    page._restore()
    assert len(said) == 2 and (tmp_path / backup.PENDING).exists()
    target = tmp_path / "log.txt"
    page._save_log()
    assert "Name 1" in target.read_text("utf-8") and "Me#1" not in target.read_text("utf-8")


def test_maps_in_a_zip(tmp_path):
    got, mine = tmp_path / "got", tmp_path / "Maps"
    got.mkdir()
    mine.mkdir()
    good, watcher = w3x({"war3map.w3i": w3i(31)}), downloads.Watcher(got)
    watcher.start()

    def pack(name, files):
        with zipfile.ZipFile(got / name, "w", zipfile.ZIP_DEFLATED) as archive:
            for key, content in files.items():
                archive.writestr(key, content)
        return got / name
    one = pack("one.zip", {"../../evil/Fun 1.w3x": good, "readme.txt": "hi", "__MACOSX/._Fun 1.w3x": b"x"})
    pack("photos.zip", {"a.jpg": b"x"})
    (got / "page.zip").write_bytes(b"<html>")
    assert watcher.look() == [] and watcher.look() == [one]
    assert downloads.add_all(one, mine) == [mine / "Download" / "Fun 1.w3x"]
    assert (mine / "Download" / "Fun 1.w3x").read_bytes() == good
    with pytest.raises(FileExistsError):
        downloads.add_all(one, mine)
    two = pack("two.zip", {"Fun 1.w3x": b"other", "b:2.w3x": good, "fake.w3x": b"<html>"})
    assert [p.name for p in downloads.add_all(two, mine)] == ["b_2.w3x"]
    with pytest.raises(OSError, match="no working map"):
        downloads.add_all(pack("bad.zip", {"fake.w3x": b"<html>"}), mine)
    assert {p.name for p in (mine / "Download").iterdir()} == {"Fun 1.w3x", "b_2.w3x"}
    assert (mine / "Download" / "Fun 1.w3x").read_bytes() == good and not (tmp_path / "evil").exists()


def test_a_line_cut_anywhere_names_nobody():
    line = (r'20:00:01 > CreateLobby {"filename": "C:\\Users\\Secret\\Maps\\Fun 1.w3x", "gameName": "Secret", '
            r'"mapPath": "D:\\Secret\\Fun 1.w3x", "players": [{"name": "Secret#1"}]}')
    assert report.anonymous(line).count('"Fun 1.w3x"') == 2
    for end in range(len(line)):
        assert "Se" not in report.anonymous(line[:end]).replace("Settings", ""), line[:end]
