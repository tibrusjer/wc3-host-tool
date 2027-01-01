"""Clicks the host's game mode on Direct Strike's opening screen.

The map has no command for this, and picks at random when its 30 seconds are over. Only
the red player gets the buttons. Nothing is clicked unless the three buttons are really
seen on the screen, in the game's own window, while that window is in front.
"""
from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from typing import Callable

from . import system
from .maps import rating_group

MAP = "direct strike"
# Button centres from the map's script, in the game's interface units: the screen is 0.6
# high, and 0.4 is the middle.
MODES = {"Classic": 0.19, "Draft": 0.405, "Mixed": 0.61}
ROW = 0.27
GAPS = (0.3, 0.5)  # empty places between the buttons
TEXT = (0.05, 0.016)  # the part of a button that holds its text
GIVE_UP = 300  # seconds after loading began
EVERY = 0.4
TRIES = 3

Pixel = Callable[[int, int], tuple[int, int, int]]


def supports(map_name: str) -> bool:
    return rating_group(map_name) == MAP


def place(width: int, height: int, x: float, y: float = ROW) -> tuple[int, int]:
    """Interface units to a pixel in the window."""
    scale = height / 0.6
    return round(width / 2 + (x - 0.4) * scale), round((0.6 - y) * scale)


def _share(pixel: Pixel, width: int, height: int, x: float) -> tuple[float, float]:
    """Parts of the area around a button centre that are golden text and dark background."""
    cx, cy = place(width, height, x)
    scale = height / 0.6
    w, h = int(TEXT[0] * scale / 2), max(int(TEXT[1] * scale / 2), 2)
    gold = dark = count = 0
    for px in range(cx - w, cx + w, 2):
        for py in range(cy - h, cy + h, 2):
            r, g, b = pixel(px, py)
            count += 1
            gold += r > 190 and g > 150 and b < 90
            dark += max(r, g, b) < 60
    return gold / count, dark / count


def buttons_shown(pixel: Pixel, width: int, height: int) -> bool:
    """Three equal golden texts on dark buttons, and nothing in between."""
    if width < height or height < 480:
        return False
    shares = [_share(pixel, width, height, x) for x in MODES.values()]
    gold = [g for g, _d in shares]
    return (all(0.05 < g < 0.25 and d > 0.55 for g, d in shares) and max(gold) - min(gold) < 0.03
            and all(_share(pixel, width, height, x)[0] < 0.01 for x in GAPS))


class Screen:
    """The game's window, through Windows. The game process itself is not touched."""

    def __init__(self):
        self._user, self._gdi = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        handle = ctypes.c_void_p
        for function, result, arguments in (
                (self._user.GetForegroundWindow, handle, []),
                (self._user.GetWindowThreadProcessId, wintypes.DWORD, [handle, ctypes.c_void_p]),
                (self._user.GetClientRect, wintypes.BOOL, [handle, ctypes.c_void_p]),
                (self._user.ClientToScreen, wintypes.BOOL, [handle, ctypes.c_void_p]),
                (self._user.GetDC, handle, [handle]),
                (self._user.ReleaseDC, ctypes.c_int, [handle, handle]),
                (self._gdi.CreateCompatibleDC, handle, [handle]),
                (self._gdi.CreateCompatibleBitmap, handle, [handle, ctypes.c_int, ctypes.c_int]),
                (self._gdi.SelectObject, handle, [handle, handle]),
                (self._gdi.BitBlt, wintypes.BOOL, [handle, *[ctypes.c_int] * 4, handle,
                                                  ctypes.c_int, ctypes.c_int, wintypes.DWORD]),
                (self._gdi.GetDIBits, ctypes.c_int, [handle, handle, wintypes.UINT, wintypes.UINT,
                                                     ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]),
                (self._gdi.DeleteObject, wintypes.BOOL, [handle]),
                (self._gdi.DeleteDC, wintypes.BOOL, [handle])):
            function.restype, function.argtypes = result, arguments

    def window(self) -> tuple[int, int, int, int] | None:
        """Position and size of the game's picture, only while the game is in front."""
        window, owner = self._user.GetForegroundWindow(), wintypes.DWORD()
        if not window:
            return None
        self._user.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value not in system.processes():
            return None
        area, corner = wintypes.RECT(), wintypes.POINT()
        if not (self._user.GetClientRect(window, ctypes.byref(area))
                and self._user.ClientToScreen(window, ctypes.byref(corner))):
            return None
        return corner.x, corner.y, area.right, area.bottom

    def capture(self, x: int, y: int, width: int, height: int) -> bytes:
        """Blue, green, red, unused for every pixel, from the top row down."""
        screen = self._user.GetDC(None)
        memory = self._gdi.CreateCompatibleDC(screen)
        bitmap = self._gdi.CreateCompatibleBitmap(screen, width, height)
        before = self._gdi.SelectObject(memory, bitmap)
        try:
            self._gdi.BitBlt(memory, 0, 0, width, height, screen, x, y, 0x00CC0020)
            self._gdi.SelectObject(memory, before)
            header = ctypes.create_string_buffer(
                b"".join(n.to_bytes(size, "little", signed=True) for n, size in (
                    (40, 4), (width, 4), (-height, 4), (1, 2), (32, 2), *[(0, 4)] * 6)), 64)
            data = ctypes.create_string_buffer(width * height * 4)
            self._gdi.GetDIBits(memory, bitmap, 0, height, data, header, 0)
            return data.raw
        finally:
            self._gdi.DeleteObject(bitmap)
            self._gdi.DeleteDC(memory)
            self._user.ReleaseDC(None, screen)

    def shown(self, window: tuple[int, int, int, int]) -> bool:
        x, y, width, height = window
        if width < height or height < 480:
            return False
        left, row = place(width, height, min(MODES.values()) - 0.03)
        right = place(width, height, max(MODES.values()) + 0.03)[0]
        half = int(height / 0.6 * 0.01) + 2
        wide = right - left
        data = self.capture(x + left, y + row - half, wide, half * 2)

        def pixel(px: int, py: int) -> tuple[int, int, int]:
            at = ((py - row + half) * wide + px - left) * 4
            return data[at + 2], data[at + 1], data[at]
        return buttons_shown(pixel, width, height)

    def click(self, x: int, y: int) -> None:
        before = wintypes.POINT()
        self._user.GetCursorPos(ctypes.byref(before))
        self._user.SetCursorPos(x, y)
        time.sleep(0.08)  # the game has to notice the pointer first
        self._user.mouse_event(0x0002, 0, 0, 0, 0)
        time.sleep(0.05)
        self._user.mouse_event(0x0004, 0, 0, 0, 0)
        time.sleep(0.05)
        self._user.SetCursorPos(before.x, before.y)


class Picker:
    """Waits for the mode screen of one game and clicks once it is there."""

    def __init__(self, log: Callable[[str], None], screen=None,
                 clock: Callable[[], float] = time.monotonic):
        self._log, self._screen, self._clock = log, screen, clock
        self.mode = ""
        self._until = self._next = 0.0
        self._seen = self._clicks = 0

    def start(self, mode: str) -> None:
        if mode not in MODES or (self._screen is None and sys.platform != "win32"):
            return
        self._screen = self._screen or Screen()
        self.mode, self._until = mode, self._clock() + GIVE_UP
        self._next, self._seen, self._clicks = 0.0, 0, 0

    def stop(self) -> None:
        self.mode = ""

    def tick(self) -> None:
        now = self._clock()
        if not self.mode or now < self._next:
            return
        self._next = now + EVERY
        if now > self._until:
            self.stop()
            return
        window = self._screen.window()
        if window is None:
            self._seen = 0
            return
        if not self._screen.shown(window):
            self._seen = 0
            if self._clicks:
                self._log(f"Chose the game mode {self.mode}")
                self.stop()
            return
        self._seen += 1
        if self._seen < 2:  # let the screen settle
            return
        if self._clicks == TRIES:
            self._log(f"Could not choose {self.mode}. Please click it yourself")
            self.stop()
            return
        x, y = place(window[2], window[3], MODES[self.mode])
        self._screen.click(window[0] + x, window[1] + y)
        self._clicks += 1
        self._seen, self._next = 0, now + 1
