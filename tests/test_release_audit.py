"""Regression tests for the audit of the 1.1.0 release."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import zipfile

import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QApplication

from conftest import ME, w3x
from wc3host import app as app_mod
from wc3host import backup, downloads
from wc3host.bridge import Bridge
from wc3host.config import Config
from wc3host.engine import Phase
from wc3host.store import Store


def test_restore_keeps_the_data_when_it_cannot_be_saved_first(tmp_path, monkeypatch):
    folder = tmp_path / "data"
    folder.mkdir()
    Config(folder).save()
    Store(folder / "host.sqlite3").close()
    backup.save(folder, tmp_path / "b.zip")
    store = Store(folder / "host.sqlite3")
    store.ban("Keep#1", "", "")
    store.close()
    backup.prepare(tmp_path / "b.zip", folder)

    def full(*_args):
        raise sqlite3.OperationalError("database or disk is full")

    def full_raw(*_args):
        raise OSError("No space left")
    monkeypatch.setattr(backup, "save", full)
    monkeypatch.setattr(backup, "_save_raw", full_raw)
    assert "not restored" in backup.apply_pending(folder)
    store = Store(folder / "host.sqlite3")
    assert [b["name"] for b in store.bans()] == ["Keep#1"]
    store.close()


def test_finished_lobby_is_not_taken_for_the_new_one(rig):
    r = rig(rehost_delay=0)
    r.open(ME, "a#1", "b#1", "c#1")
    r.screen("LOADING_SCREEN")
    r.wait(400)
    r.screen("SCORE_SCREEN")
    for _ in range(200):
        r.wait(0.25)
        if r.engine.phase is Phase.CREATING:
            break
    assert r.engine.phase is Phase.CREATING
    counter, milestones = r.config.profile.counter, []
    r.engine.on_milestone = milestones.append
    r.roster(ME, "a#1", "b#1", "c#1", name="TD #1")  # a late word about the old lobby
    assert r.engine.phase is Phase.CREATING
    assert r.config.profile.counter == counter and not milestones
    r.event("MultiplayerGameCreateResult", details={"success": True})
    r.roster(ME, None, None, None, name=f"TD #{counter}")
    assert r.engine.phase is Phase.LOBBY and milestones == ["open"]


class Page:
    def deleteLater(self):
        pass

    def blockSignals(self, _on):
        pass

    def close(self):
        pass


@pytest.fixture
def bridge(monkeypatch):
    QApplication.instance() or QApplication([])
    b = Bridge(port=0)
    b.calls = []
    monkeypatch.setattr(b, "_connect_game", lambda: b.calls.append(b._url[-5:]))
    yield b
    b.close()


def hello(bridge, page, guid):
    if page not in bridge._pages:
        bridge._pages.append(page)
    bridge._hello(page, json.dumps({"url": f"ws://127.0.0.1:1/webui-socket/{guid}"}))


def test_reloaded_page_takes_over_when_the_old_one_closes(bridge):
    old, new = Page(), Page()
    hello(bridge, old, "11111")
    bridge._live = True
    hello(bridge, new, "22222")
    assert bridge.calls == ["11111"]  # a live session is left alone
    bridge._page_closed(old)
    assert bridge.calls == ["11111", "22222"] and bridge._owner is new


def test_a_waiting_page_that_left_is_forgotten(bridge):
    old, new = Page(), Page()
    hello(bridge, old, "11111")
    bridge._live = True
    hello(bridge, new, "22222")
    bridge._page_closed(new)
    bridge._page_closed(old)
    assert bridge.calls == ["11111"] and bridge._owner is None


@pytest.fixture
def browse(window, tmp_path):
    page, mine = window.browse, tmp_path / "Mine"
    mine.mkdir()
    page.config.settings.maps_dir = str(mine)
    files = [tmp_path / "x1.w3x", tmp_path / "x2.w3x"]
    for file in files:
        file.write_bytes(w3x({}))

    class Downloads:
        batches = [files]

        def look(self):
            return self.batches.pop() if self.batches else []
    page.watcher = Downloads()
    page._look()
    return page


def test_added_map_can_be_hosted_while_another_waits(browse):
    browse._add()
    added = browse._new
    browse._look()
    assert added and browse._new == added and not browse.use.isHidden()
    browse._dismiss()
    assert browse._ready.name == "x2.w3x" and not browse.add.isHidden()


def test_failed_add_is_still_told_when_another_waits(browse, monkeypatch):
    def full(*_args):
        raise OSError("disk full")
    monkeypatch.setattr(downloads, "add_all", full)
    browse._add()
    browse._look()
    assert browse.news_text.text() == "x1.w3x could not be added: disk full. x2.w3x is downloaded."
    assert browse._ready.name == "x2.w3x"


def test_oversized_map_does_not_stop_the_rest_of_the_zip(tmp_path, monkeypatch):
    monkeypatch.setattr(downloads, "MAX_MAP", 5000)
    mine = tmp_path / "Maps"
    mine.mkdir()
    path = tmp_path / "pack.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("a.w3x", w3x({}))
        archive.writestr("big.w3x", w3x({}) + bytes(9000))
        archive.writestr("c.w3x", w3x({}))
    assert [p.name for p in downloads.add_all(path, mine)] == ["a.w3x", "c.w3x"]
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("big.w3x", w3x({}) + bytes(9000))
    with pytest.raises(OSError, match="too large"):
        downloads.add_all(path, mine)
    assert len(list((mine / "Download").iterdir())) == 2


def test_crash_in_a_worker_is_shown_from_the_main_thread(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    shown, passed_on = [], []
    monkeypatch.setattr(app_mod.QMessageBox, "critical", lambda _parent, _title, text: shown.append(
        (threading.current_thread() is threading.main_thread(), text)))
    reporter = app_mod.CrashReporter(tmp_path / "crash.log", lambda *a: passed_on.append(a))
    monkeypatch.setattr("sys.excepthook", reporter.hook)

    class Job(QThread):
        def run(self):
            raise RuntimeError("worker broke")
    job = Job()
    job.start()
    assert job.wait(5000)
    assert not shown and passed_on
    end = time.monotonic() + 5
    while not shown and time.monotonic() < end:
        app.processEvents()
    assert len(shown) == 1 and shown[0][0] and "worker broke" in shown[0][1]
    assert "worker broke" in (tmp_path / "crash.log").read_text("utf-8")


def test_closing_maximized_keeps_the_normal_size(window, monkeypatch):
    monkeypatch.setattr(window, "demo", False)
    window.resize(1000, 700)
    window.show()
    window.showMaximized()
    QApplication.processEvents()
    assert window.width() != 1000
    window.close()
    settings = window.engine.config.settings
    assert (settings.window_width, settings.window_height) == (1000, 700)
