"""Lifecycle tests for Discord, Epic War, OpenLobbies, and AppUpdates against a local HTTP server."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from PySide6.QtWidgets import QApplication

from wc3host import discord, epicwar, online, updates


def _spin(app, condition, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return
        time.sleep(0.005)
    pytest.fail("timed out waiting for HTTP response")


@pytest.fixture
def server():
    state = {"status": 200, "body": b"{}", "ctype": "application/json", "requests": []}

    class Handler(BaseHTTPRequestHandler):
        def _respond(self):
            length = int(self.headers.get("Content-Length") or 0)
            payload = self.rfile.read(length) if length else b""
            state["requests"].append((self.command, self.path, payload, self.headers.get("User-Agent")))
            self.send_response(state["status"])
            self.send_header("Content-Type", state["ctype"])
            self.send_header("Content-Length", str(len(state["body"])))
            self.end_headers()
            self.wfile.write(state["body"])

        def do_GET(self):
            self._respond()

        def do_POST(self):
            self._respond()

        def log_message(self, *_args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", state
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_discord_test_feedback(app, monkeypatch, server):
    url, state = server
    monkeypatch.setattr(discord, "valid", lambda u: u.startswith(url) or u.startswith("https://discord.com/"))
    logs, results = [], []
    client = discord.Discord(logs.append)
    client.test_result.connect(lambda ok, msg: results.append((ok, msg)))

    assert not client.send("not-a-url", "hi", test=True)
    assert results == [(False, "That is not a Discord webhook address.")]
    results.clear()

    state["status"], state["body"] = 204, b""
    assert client.send(url + "/hook", "hello", test=True)
    _spin(app, lambda: results)
    assert results == [(True, "Test message sent to Discord.")]
    assert json.loads(state["requests"][-1][2])["allowed_mentions"] == {"parse": []}

    results.clear()
    state["status"] = 404
    client.send(url + "/hook", "hello", test=True)
    _spin(app, lambda: results)
    assert results[0][0] is False and "404" in results[0][1]
    assert logs and "hook" not in logs[-1]
    client.deleteLater()
    app.processEvents()


def test_online_and_updates_and_epicwar_lifecycle(app, monkeypatch, server):
    url, state = server

    # OpenLobbies
    monkeypatch.setattr(online, "URL", url + "/gamelist")
    state["body"] = json.dumps({"body": [{"map": "Fun 1.0.w3x"}]}).encode()
    found, failed = [], []
    lobbies = online.OpenLobbies()
    lobbies.found.connect(found.append)
    lobbies.failed.connect(lambda: failed.append(True))
    lobbies.check()
    _spin(app, lambda: found)
    assert found == [["Fun 1.0.w3x"]]
    assert state["requests"][-1][3].startswith("WC3HostTool/")

    state["status"] = 500
    lobbies.check()
    _spin(app, lambda: failed)

    # AppUpdates
    monkeypatch.setattr(updates, "LATEST", url + "/latest")
    state["status"] = 200
    state["body"] = b'{"tag_name": "v99.0.0"}'
    avail, cur, upd_fail = [], [], []
    upd = updates.AppUpdates()
    upd.available.connect(avail.append)
    upd.current.connect(lambda: cur.append(True))
    upd.failed.connect(lambda: upd_fail.append(True))
    upd.check()
    _spin(app, lambda: avail)
    assert avail == ["99.0.0"]

    state["body"] = b'{"tag_name": "v1.0.0"}'
    upd.check()
    _spin(app, lambda: cur)

    state["body"] = b"not json"
    upd.check()
    _spin(app, lambda: upd_fail)

    # Epic War search
    monkeypatch.setattr(epicwar, "SITE", url + "/maps/")
    state["status"], state["ctype"], state["body"] = 200, "text/html", b"<p>No maps found</p>"
    ew_found, ew_fail = [], []
    search = epicwar.Search()
    search.found.connect(lambda maps, more: ew_found.append((maps, more)))
    search.failed.connect(lambda: ew_fail.append(True))
    search.start("fun", "time", 1)
    _spin(app, lambda: ew_found)
    assert ew_found == [([], False)]

    state["body"] = b"<html>bad</html>"
    search.start("fun", "time", 1)
    _spin(app, lambda: ew_fail)
    for obj in (lobbies, upd, search):
        obj.deleteLater()
    app.processEvents()
