"""Takes maps the host downloaded with a browser into the maps folder."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from .maps import EXTENSIONS
from .mpq import Archive


def is_map(path: Path) -> bool:
    """A real map, not a web page or something else with a map's name."""
    try:
        with Archive(path):
            return True
    except (OSError, ValueError):
        return False


def target_folder(maps_dir: Path) -> Path:
    """Where Warcraft III puts maps from lobbies, too."""
    return maps_dir if maps_dir.name.casefold() == "download" else maps_dir / "Download"


def add(path: Path, maps_dir: Path) -> Path:
    """Copy a map to the maps folder. An existing file is never replaced: OSError."""
    folder = target_folder(maps_dir)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / path.name
    if target.exists():
        raise FileExistsError(f"{path.name} is already in your maps folder")
    part = target.with_name(target.name + ".part")
    try:
        shutil.copyfile(path, part)
        os.rename(part, target)
    finally:
        part.unlink(missing_ok=True)
    return target


class Watcher:
    """Finds maps that appear in the downloads folder after start()."""

    def __init__(self, folder: Path):
        self.folder = folder
        self._known: dict[str, tuple[int, int]] | None = None
        self._last: dict[str, tuple[int, int]] = {}

    @property
    def active(self) -> bool:
        return self._known is not None

    def start(self) -> None:
        if not self.active:
            self._known = self._last = self._list()

    def _list(self) -> dict[str, tuple[int, int]]:
        found = {}
        try:
            with os.scandir(self.folder) as entries:
                for entry in entries:
                    if os.path.splitext(entry.name)[1].casefold() in EXTENSIONS and entry.is_file():
                        info = entry.stat()
                        found[entry.name] = (info.st_size, info.st_mtime_ns)
        except OSError:
            pass
        return found

    def look(self) -> list[Path]:
        """Maps finished since the last look. Each is reported once."""
        if self._known is None:
            return []
        now, ready = self._list(), []
        for name, state in now.items():
            # unchanged between two looks: the browser has finished writing
            if state[0] and self._known.get(name) != state and self._last.get(name) == state:
                self._known[name] = state
                if is_map(self.folder / name):
                    ready.append(self.folder / name)
        self._last = now
        return ready
