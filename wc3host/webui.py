"""Install the small script that tells this tool where the game's websocket is.

Warcraft III loads `_retail_/webui/index.html` instead of its built-in page when the
"Allow Local Files" setting is on. It loads only one page, and other tools (LGNbot,
WC3 Multi-Tool) use the same file name. We never run inside their page: it is set aside
unchanged while our own page is installed, and put back on removal.
"""
from __future__ import annotations

from pathlib import Path

PORT = 38917
SCRIPT = "wc3host.js"
SET_ASIDE = "index.html.before-wc3host"
OWN = "<!-- page created by WC3 Host Tool -->"

PAGE = f"""<!DOCTYPE html>
{OWN}
<html>
<head>
<meta charset="utf-8">
<title>Warcraft III</title>
<meta name="viewport" content="width=device-width, minimum-scale=1.0, initial-scale=1.0, minimal-ui">
<script>window.__DEBUG = false;</script>
</head>
<body>
<div id="root"></div>
<div id="portal"></div>
<script src="gluemanager.js"></script>
<script src="{SCRIPT}"></script>
</body>
</html>
"""

JAVASCRIPT = """// WC3 Host Tool: reports the address of the game's local websocket to the tool.
(function () {
  "use strict";
  var guid = new URLSearchParams(window.location.search).get("guid");
  if (!guid) return;
  function connect() {
    var socket = new WebSocket("ws://127.0.0.1:%d");
    socket.onopen = function () {
      socket.send(JSON.stringify({
        type: "hello",
        url: "ws://" + window.location.host + "/webui-socket/" + guid
      }));
    };
    socket.onclose = function () { window.setTimeout(connect, 3000); };
  }
  connect();
})();
""" % PORT


def folder(install_dir: str | Path) -> Path:
    return Path(install_dir, "_retail_", "webui")


def _is_own(page: Path) -> bool:
    return page.is_file() and OWN.encode() in page.read_bytes()


def other_page(install_dir: str | Path) -> bool:
    """True when another tool's page is the active one."""
    page = folder(install_dir) / "index.html"
    return page.is_file() and not _is_own(page)


def is_installed(install_dir: str | Path) -> bool:
    web = folder(install_dir)
    try:
        return ((web / "index.html").read_bytes() == PAGE.encode()
                and (web / SCRIPT).read_bytes() == JAVASCRIPT.encode())
    except OSError:
        return False


def install(install_dir: str | Path) -> None:
    web = folder(install_dir)
    if not web.parent.is_dir():
        raise FileNotFoundError(f"{web.parent} does not exist")
    web.mkdir(exist_ok=True)
    page = web / "index.html"
    (web / SCRIPT).write_bytes(JAVASCRIPT.encode())
    moved = other_page(install_dir)
    if moved:
        page.replace(web / SET_ASIDE)
    try:
        page.write_bytes(PAGE.encode())
    except OSError:
        if moved:
            (web / SET_ASIDE).replace(page)
        raise


def uninstall(install_dir: str | Path) -> None:
    web = folder(install_dir)
    page = web / "index.html"
    # If another tool has written its page again since, that newer page stays.
    if not other_page(install_dir):
        page.unlink(missing_ok=True)
        if (web / SET_ASIDE).is_file():
            (web / SET_ASIDE).replace(page)
    (web / SCRIPT).unlink(missing_ok=True)
