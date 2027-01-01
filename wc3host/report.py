"""Helps to report a problem without giving away who played."""
from __future__ import annotations

import platform
import re
from pathlib import PureWindowsPath
from urllib.parse import urlencode

from . import __version__
from .updates import REPOSITORY

# Only these texts stay readable. Everything else in the log could name somebody.
_KEPT = {"screen", "mapName", "mapSize", "mapSpeed", "suggested_players", "settingObservers",
         "settingVisibility", "playerRegion"}
_FILES = {"filename", "mapPath"}
_LINE = re.compile(r"(\d\d:\d\d:\d\d )(?:([<>] \w+)(.*)|(connected|disconnected))$")
# A text, with the key before it if it has one. The last one may be cut off.
_TEXT = re.compile(r'(?:"(\w+)":\s*)?"((?:[^"\\]|\\.)*)("|\\?$)(\s*:)?')


def issue_url() -> str:
    body = (f"**What happened?**\n\n\n**What did you expect?**\n\n\n**Map and roughly when it happened:**\n\n\n"
            f"Version {__version__}, Windows {platform.version()}\n\n"
            "If you can, attach the file from Settings > Save log without names.")
    return f"https://github.com/{REPOSITORY}/issues/new?" + urlencode({"body": body})


def anonymous(log: str) -> str:
    """The log with every name replaced. The same name always gets the same number."""
    numbers: dict[str, int] = {}

    def swap(found: re.Match) -> str:
        key, value, end, colon = found.groups()
        if colon:  # a key whose value is not a text
            return found[0] if re.fullmatch(r"\w+", value) else f'"?"{colon}'
        start = f'"{key}": ' if key else ""
        if not value or key in _KEPT:
            return f'{start}"{value}"'
        if key in _FILES and end == '"':  # of a path that was cut off, the end may be a user name
            return f'{start}"{PureWindowsPath(value.replace(chr(92) * 2, chr(92))).name}"'
        return f'{start}"Name {numbers.setdefault(value, len(numbers) + 1)}"'

    lines = []
    for line in log.splitlines():
        found = _LINE.match(line)
        if found:
            lines.append(found[1] + (found[4] or found[2] + _TEXT.sub(swap, found[3])))
    return "\n".join([f"WC3 Host Tool {__version__}, Windows {platform.version()}", *lines, ""])
