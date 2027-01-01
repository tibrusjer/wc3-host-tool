"""Takes maps the host downloaded with a browser into the maps folder."""
from __future__ import annotations

import os
import re
import shutil
import zipfile
import zlib
from pathlib import Path

from .maps import EXTENSIONS
from .mpq import Archive


WATCHED = EXTENSIONS | {".zip"}
MAX_MAP = 512_000_000  # far above what the game takes; stops a zip that unpacks without end
MAX_ZIP_TOTAL = 1_000_000_000
MAX_ZIP_MAPS = 200
_RESERVED = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$", re.I)


def _safe_name(raw_name: str) -> str:
    leaf = re.sub(r'[<>:"|?*\x00-\x1f]', "_", re.split(r"[\\/]", raw_name)[-1])
    stem, ext = os.path.splitext(leaf)
    stem = stem.rstrip(" .")
    if not stem:
        return ""
    if _RESERVED.fullmatch(stem):
        stem = "_" + stem
    return stem + ext


def _maps_in(archive: zipfile.ZipFile) -> list[tuple[zipfile.ZipInfo, str]]:
    """Maps in a zip with the file name each gets. Folders inside the zip are ignored."""
    found = {}
    for info in archive.infolist():
        name = _safe_name(info.filename)
        if name and os.path.splitext(name)[1].casefold() in EXTENSIONS and not name.startswith("._"):
            found.setdefault(name.casefold(), (info, name))
            if len(found) >= MAX_ZIP_MAPS:
                break
    return list(found.values())


def is_zip_with_maps(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as archive:
            return bool(_maps_in(archive))
    except (OSError, ValueError, NotImplementedError, zipfile.BadZipFile):
        return False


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


def add_all(path: Path, maps_dir: Path) -> list[Path]:
    """Add a map, or all maps in a zip. Maps that are already there are left alone."""
    if path.suffix.casefold() != ".zip":
        return [add(path, maps_dir)]
    folder = target_folder(maps_dir)
    folder.mkdir(parents=True, exist_ok=True)
    added, present, too_large, total_left = [], 0, False, MAX_ZIP_TOTAL
    try:
        with zipfile.ZipFile(path) as archive:
            for info, name in _maps_in(archive):
                target = folder / name
                if target.exists():
                    present += 1
                    continue
                if info.file_size > min(MAX_MAP, total_left):
                    too_large = True  # the other maps can still be added
                    continue
                part = target.with_name(name + ".part")
                try:
                    left = min(MAX_MAP, total_left)
                    written = 0
                    with archive.open(info) as data, open(part, "wb") as out:
                        while left >= 0 and (block := data.read(1 << 20)):
                            left -= len(block)
                            written += len(block)
                            out.write(block)
                    total_left -= written
                    if left < 0:
                        too_large = True
                    elif is_map(part):
                        os.rename(part, target)
                        added.append(target)
                finally:
                    part.unlink(missing_ok=True)
    except (RuntimeError, NotImplementedError, EOFError, zlib.error, zipfile.BadZipFile) as error:
        if not added:
            raise OSError("the zip is damaged or has a password") from error
    if not added:
        raise FileExistsError(f"The maps in {path.name} are already in your maps folder") if present \
            else OSError("the zip is too large" if too_large else "there is no working map in it")
    return added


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
                    if os.path.splitext(entry.name)[1].casefold() in WATCHED and entry.is_file():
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
                check = is_zip_with_maps if name.casefold().endswith(".zip") else is_map
                if check(self.folder / name):
                    ready.append(self.folder / name)
        self._last = now
        return ready
