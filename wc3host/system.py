"""Windows specifics: find Warcraft III, its settings and its launcher."""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

if sys.platform == "win32":
    import winreg
    import winsound

_GAME_KEY = r"Software\Blizzard Entertainment\Warcraft III"
_LOCAL_FILES = "Allow Local Files"
_UNINSTALL = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
CLOUD_ONLY = 0x00400000 | 0x00040000 | 0x00001000
_KERNEL32 = None


def _registry(root, key: str, name: str):
    try:
        with winreg.OpenKey(root, key) as handle:
            return winreg.QueryValueEx(handle, name)[0]
    except OSError:
        return None


def _candidates(registry_name: str, folder: str):
    if sys.platform != "win32":
        return
    location = _registry(winreg.HKEY_LOCAL_MACHINE, rf"{_UNINSTALL}\{registry_name}",
                         "InstallLocation")
    if location:
        yield Path(location)
    for variable in ("ProgramFiles(x86)", "ProgramFiles"):
        if os.environ.get(variable):
            yield Path(os.environ[variable], folder)
    for drive in "CDEFGH":
        for parent in ("", "Games", "Games\\Battle.net", "Battle.net"):
            yield Path(f"{drive}:\\", parent, folder)


def find_install() -> Path | None:
    return next((p for p in _candidates("Warcraft III", "Warcraft III")
                 if (p / "_retail_").is_dir()), None)


def find_maps() -> Path | None:
    """Documents\\Warcraft III\\Maps, also when Documents lives in OneDrive."""
    documents = None
    if sys.platform == "win32":
        documents = _registry(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders", "Personal")
    folder = Path(os.path.expandvars(documents) if documents else Path.home() / "Documents",
                  "Warcraft III", "Maps")
    return folder if folder.is_dir() else None


def find_replays(maps_dir: str | Path | None = None) -> Path | None:
    """Holds one folder per Battle.net account."""
    if maps_dir:
        base = Path(maps_dir)
        candidates = [base.parent / "BattleNet"]
        if base.name.casefold() == "download":
            candidates.append(base.parent.parent / "BattleNet")
        for folder in candidates:
            if folder.is_dir():
                return folder
    maps = find_maps()
    folder = maps.parent / "BattleNet" if maps else None
    return folder if folder and folder.is_dir() else None


def set_app_id(app_id: str = "WC3HostTool") -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
        except (AttributeError, OSError):
            pass


def play_alert() -> None:
    if sys.platform == "win32":
        try:
            winsound.PlaySound("SystemExclamation", winsound.SND_ALIAS | winsound.SND_ASYNC)
        except RuntimeError:
            pass  # no sound device


def local_files_allowed() -> bool:
    return sys.platform == "win32" and _registry(
        winreg.HKEY_CURRENT_USER, _GAME_KEY, _LOCAL_FILES) == 1


def allow_local_files() -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _GAME_KEY) as key:
        winreg.SetValueEx(key, _LOCAL_FILES, 0, winreg.REG_DWORD, 1)


class _Process(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
                ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
                ("name", wintypes.WCHAR * 260)]


def _kernel32():
    global _KERNEL32
    if _KERNEL32 is None:
        kernel = ctypes.WinDLL("kernel32")
        kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        for function in (kernel.Process32FirstW, kernel.Process32NextW):
            function.argtypes = [wintypes.HANDLE, ctypes.POINTER(_Process)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        _KERNEL32 = kernel
    return _KERNEL32


def is_running(program: str = "Warcraft III.exe") -> bool:
    """Look the program up in Windows' process list. The process itself is not opened."""
    if sys.platform != "win32":
        return False
    kernel = _kernel32()
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (None, wintypes.HANDLE(-1).value):
        return False
    try:
        entry = _Process(size=ctypes.sizeof(_Process))
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.name.casefold() == program.casefold():
                return True
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
        return False
    finally:
        kernel.CloseHandle(snapshot)


def launch_game() -> bool:
    """Start Warcraft III through Battle.net, which also signs in."""
    for folder in _candidates("Battle.net", "Battle.net"):
        program = folder / "Battle.net.exe"
        if program.is_file():
            subprocess.Popen([str(program), "--exec=launch W3"], close_fds=True)
            return True
    return False
