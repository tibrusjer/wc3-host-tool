"""Saves settings, bans, notes and history to one file and brings them back.

A restore is only prepared while the tool runs. It is carried out at the next start, before
anything is opened, and what it replaces is saved first.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path, PureWindowsPath
from time import strftime

CONFIG, DATABASE = "config.json", "host.sqlite3"
LIMITS = {CONFIG: 20_000_000, DATABASE: 1_000_000_000}
PENDING = "restore.zip"
TABLES = {"bans", "admins", "ratings", "games"}


def save(folder: Path, target: Path) -> None:
    """Works while the tool is running, too."""
    part, copy = target.with_name(target.name + ".part"), folder / "backup.tmp"
    try:
        copy.unlink(missing_ok=True)
        with closing(sqlite3.connect(folder / DATABASE)) as db, closing(sqlite3.connect(copy)) as out:
            db.backup(out)
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(folder / CONFIG, CONFIG)
            archive.write(copy, DATABASE)
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
        copy.unlink(missing_ok=True)


def _unpack(source: Path, folder: Path) -> dict[str, Path]:
    """Checked copies of both files. ValueError: not a backup."""
    made = {name: folder / f"{name}.restored" for name in LIMITS}
    try:
        with zipfile.ZipFile(source) as archive:
            for name, path in made.items():
                if archive.getinfo(name).file_size > LIMITS[name]:
                    raise ValueError("too large")
                left = LIMITS[name]
                with archive.open(name) as data, open(path, "wb") as out:
                    while block := data.read(1 << 20):
                        left -= len(block)
                        if left < 0:
                            raise ValueError("too large")
                        out.write(block)
        raw = json.loads(made[CONFIG].read_text("utf-8"))
        if not isinstance(raw, dict) or not all(
                isinstance(raw.get(key), dict) for key in ("settings", "profiles")):
            raise ValueError("no settings")
        with closing(sqlite3.connect(made[DATABASE])) as db:
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("damaged")
            kinds = db.execute("SELECT type, name, sql FROM sqlite_master").fetchall()
            if not TABLES <= {name for kind, name, _sql in kinds if kind == "table"} or any(
                    kind in ("trigger", "view")
                    or (isinstance(sql, str) and sql.lstrip().upper().startswith("CREATE VIRTUAL TABLE"))
                    for kind, _name, sql in kinds):
                raise ValueError("another database")
    except (KeyError, RuntimeError, NotImplementedError, EOFError, zipfile.BadZipFile, sqlite3.Error,
            ValueError) as error:
        _clear(made)
        raise ValueError("This is not a backup of WC3 Host Tool, or it is damaged.") from error
    except BaseException:
        _clear(made)
        raise
    return made


def _clear(made: dict[str, Path]) -> None:
    for path in made.values():
        path.unlink(missing_ok=True)


def prepare(source: Path, folder: Path) -> None:
    """Check a backup and keep it for the next start."""
    _clear(_unpack(source, folder))
    part = folder / (PENDING + ".part")
    try:
        shutil.copyfile(source, part)
        os.replace(part, folder / PENDING)
    finally:
        part.unlink(missing_ok=True)


def _adapt(path: Path, maps_dir: str) -> None:
    """Point a backup from another PC to this PC's folders."""
    raw = json.loads(path.read_text("utf-8"))
    settings = raw["settings"]
    if not (Path(str(settings.get("install_dir") or "-")) / "_retail_").is_dir():
        settings["install_dir"] = ""
    old = settings.get("maps_dir")
    if isinstance(old, str) and old and not Path(old).is_dir():
        settings["maps_dir"] = maps_dir

        def move(name):
            if maps_dir and isinstance(name, str) and PureWindowsPath(name).is_relative_to(old):
                return str(Path(maps_dir, PureWindowsPath(name).relative_to(old)))
            return name
        for owner, key in [(settings, "favourites"), *((p, "maps") for p in raw["profiles"].values()
                                                       if isinstance(p, dict))]:
            if isinstance(owner.get(key), list):
                owner[key] = [move(name) for name in owner[key]]
    path.write_text(json.dumps(raw, indent=2, ensure_ascii=False), "utf-8")


def _save_raw(folder: Path, target: Path) -> None:
    """Raw file backup fallback when the current database cannot be opened by SQLite."""
    part = target.with_name(target.name + ".part")
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in (CONFIG, DATABASE):
                path = folder / name
                if path.exists():
                    archive.write(path, name)
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)


def apply_pending(folder: Path, maps_dir: str = "") -> str | None:
    """Carry out a prepared restore. Returns what to tell the user, if anything."""
    pending = folder / PENDING
    if not pending.exists():
        return None
    made: dict[str, Path] = {}
    try:
        made = _unpack(pending, folder)
        _adapt(made[CONFIG], maps_dir)
        before = folder / f"before-restore-{strftime('%Y%m%d-%H%M%S')}.zip"
        if (folder / CONFIG).exists() and (folder / DATABASE).exists():
            try:
                save(folder, before)
            except sqlite3.Error:
                try:
                    _save_raw(folder, before)
                except OSError:
                    before.unlink(missing_ok=True)
        for suffix in ("-journal", "-wal", "-shm"):
            (folder / (DATABASE + suffix)).unlink(missing_ok=True)
        # The database first: if that fails because it is in use, nothing has changed.
        os.replace(made[DATABASE], folder / DATABASE)
        os.replace(made[CONFIG], folder / CONFIG)
    except (OSError, ValueError, sqlite3.Error) as error:
        return f"The backup was not restored. {error}"
    else:
        return "The backup is restored." + (
            f" What you had before is saved as {before.name} in {folder}." if before.exists() else "")
    finally:
        _clear(made)
        pending.unlink(missing_ok=True)
