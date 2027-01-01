"""Shared fixtures and binary builders for the test suite."""
from __future__ import annotations

import os
import struct
import zlib

import pytest
from PySide6.QtWidgets import QApplication

from wc3host import mpq, replay
from wc3host.config import Config
from wc3host.engine import Engine
from wc3host.store import Store
from wc3host.ui.window import MainWindow


def pytest_configure(config):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ME = "Host#1"
INIT = [f"init pid {i} {n}" for i, n in enumerate(("A#1", "B#1", "C#1", "D#1"))]
STATS = [
    *INIT,
    r'VarP 0 Game\ Mode\ Round\ 1 = "Mixed"',
    r'VarP 1 Game\ Mode\ Round\ 1 = "Mixed"',
    r'VarP 0 Hero\ 1 = "Far\ Seer"',
    r"VarP 0 Hero\ 1\ Level = 2",
    r"VarP 0 Hero\ 1\ Level = 5",
    r'VarP 0 Hero\ 2 = "Lich"',
    "VarP 0 Gold += 2",
    "VarP 0 Gold += 3",
    "VarP 0 Gold -= 1",
    r"VarP 0 Card\ 1 = 1747988528",
    r"VarP 0 U1747988550\ C += 1",
    "VarP 0 bad = x",
]
TEAMS = {0: ["A#1", "B#1"], 1: ["C#1", "D#1"]}


class Rig:
    def __init__(self, tmp_path, **profile):
        self.now = 100.0
        self.out = []
        self.config = Config(tmp_path)
        self.map = tmp_path / "Test_TD_1.0.w3x"
        self.map.write_bytes(b"")
        self.config.settings.ratings = True
        p = self.config.profile
        p.maps, p.welcome, p.lobby_name = [str(self.map)], "", "TD #{n}"
        p.rehost = True
        for key, value in profile.items():
            setattr(p, key, value)
        self.store = Store(":memory:")
        self.engine = Engine(
            self.config, self.store, lambda m, d: self.out.append((m, d)), lambda: self.now
        )
        self.log = []
        self.engine.on_log = self.log.append
        self.slots = [None] * 4

    def event(self, kind, **payload):
        self.engine.handle({"messageType": kind, "payload": payload})

    def screen(self, name):
        self.event("SetGlueScreen", screen=name)

    def roster(self, *names, host=True, name="TD #1"):
        self.slots = list(names)
        self.event(
            "GameLobbySetup",
            isHost=host,
            lobbyName=name,
            mapData={"mapPath": str(self.map)},
            players=[
                {
                    "slot": i,
                    "slotStatus": 2 if n else 0,
                    "slotType": 0,
                    "team": i // 2,
                    "name": n or "",
                    "id": i,
                    "isSelf": n == ME,
                }
                for i, n in enumerate(names)
            ],
        )

    def wait(self, seconds):
        for _ in range(int(seconds * 4)):
            self.now += 0.25
            self.engine.tick()

    def sent(self, name):
        return [d for m, d in self.out if m == name]

    def chat(self, sender, text):
        self.event("ChatMessage", message={"source": "gameChat", "sender": sender, "content": text})

    def said(self):
        return [d["content"] for d in self.sent("SendGameChatMessage")]

    def open(self, *names):
        self.engine.connected()
        assert self.engine.start_hosting() is None
        self.wait(0.5)
        self.event("GameList", games=[{"region": "eu"}])
        self.event("MultiplayerGameCreateResult", details={"success": True})
        self.roster(*(names or (ME, None, None, None)))


def encrypt(data: bytes, key: int) -> bytes:
    b, out = 0xEEEEEEEE, []
    for plain in struct.unpack(f"<{len(data) // 4}I", data):
        b = (b + mpq._CRYPT[0x400 + (key & 0xFF)]) & 0xFFFFFFFF
        out.append(plain ^ (key + b) & 0xFFFFFFFF)
        key = (((~key << 21) + 0x11111111) | (key >> 11)) & 0xFFFFFFFF
        b = (plain + b + (b << 5) + 3) & 0xFFFFFFFF
    return struct.pack(f"<{len(out)}I", *out)


def w3x(files, title="Header", players=4, file_flags=None) -> bytes:
    """A map: the 512-byte header, then an archive with configurable block payloads."""
    body, blocks, hashes = b"", b"", [b"\xff" * 16] * 8
    file_flags = file_flags or {}
    for i, (name, entry) in enumerate(files.items()):
        if isinstance(entry, tuple):
            data, real_size, flags = entry
        else:
            data, real_size, flags = entry, len(entry), file_flags.get(name, 0x80000000)
        blocks += struct.pack("<4I", 32 + len(body), len(data), real_size, flags)
        body += data
        at = mpq._hash(name, 0) % 8
        while hashes[at] != b"\xff" * 16:
            at = (at + 1) % 8
        hashes[at] = struct.pack("<4I", mpq._hash(name, 1), mpq._hash(name, 2), 0, i)
    table = encrypt(b"".join(hashes), mpq._hash("(hash table)", 3))
    tail = encrypt(blocks, mpq._hash("(block table)", 3))
    end = 32 + len(body)
    head = b"MPQ\x1a" + struct.pack(
        "<IIHHIIII", 32, end + len(table) + len(tail), 0, 3, end, end + len(table), 8, len(files)
    )
    front = b"HM3W\0\0\0\0" + title.encode() + b"\0" + struct.pack("<II", 0, players)
    return front.ljust(512, b"\0") + head + body + table + tail


def w3i(version, teams=(("TRIGSTR_007", 0b0101), ("East", 0b1010))) -> bytes:
    data = struct.pack("<3I", version, 1, 1) + (bytes(16) if version >= 28 else b"")
    data += b"TRIGSTR_001\0Some|cffff0000one|r\0\0\0" + bytes(56) + struct.pack("<I", 0x40) + b"Z"
    data += b"\xff" * 4 + b"Loading.mdx\0\0\0\0" + bytes(70)
    data += struct.pack("<I", 4)
    for n in range(4):
        data += struct.pack("<4I", n, 1, 1, 0) + b"P\0" + (bytes(4) if version >= 39 else b"")
        data += struct.pack("<2f", 100.0 * n, -64) + bytes(16 if version >= 31 else 8)
    data += struct.pack("<I", len(teams))
    for name, members in teams:
        data += struct.pack("<2I", 3, members) + name.encode() + b"\0"
    return data + bytes(20)


def w3g(game="L", leaves=(), messages=(), length=1200, names=("A#1", "B#1", "C#1", "D#1")) -> bytes:
    """A small but complete replay. leaves: (player number, second, result)."""
    def player(n, name):
        return bytes([0 if n == 1 else 0x16, n]) + name.encode() + b"\0\x01\0"

    data = b"\x10\x01\0\0" + player(1, names[0]) + game.encode() + b"\0\0settings\0" + bytes(12)
    for n, name in enumerate(names[1:], 2):
        data += player(n, name) + bytes(4)
    data += b"\x39\x02" + struct.pack("<I", 3) + b"abc"
    slots = b"".join(
        bytes([n, 100, 2, 0, (n - 1) // 2, 0, 0, 0, 100]) for n in range(1, len(names) + 1)
    )
    table = bytes([len(names)]) + slots + bytes(6)
    data += b"\x19" + struct.pack("<H", len(table)) + table
    for i, text in enumerate(messages):
        action = b"\x6bMMD.Dat\0" + f"val:{i}".encode() + b"\0" + text.encode() + b"\0" + bytes(4)
        data += b"\x1f" + struct.pack("<HH", len(action) + 2, 0) + action
    clock = 0
    for n, second, result in [*leaves, (None, length, 0)]:
        while clock < second * 1000:
            step = min(60000, second * 1000 - clock)
            clock += step
            data += b"\x1f" + struct.pack("<HH", 2, step)
        if n:
            data += b"\x17" + struct.pack("<IBII", 1, n, result, 0)
    packer = zlib.compressobj()
    block = packer.compress(data) + packer.flush(zlib.Z_SYNC_FLUSH)
    head = replay.MAGIC + struct.pack("<5I", 0x44, 0, 1, len(data), 1) + b"PX3W" + struct.pack("<I", 10200)
    return head.ljust(0x44, b"\0") + struct.pack("<III", len(block), len(data), 0) + block


@pytest.fixture
def rig(tmp_path):
    return lambda **profile: Rig(tmp_path, **profile)


@pytest.fixture
def window(tmp_path):
    app = QApplication.instance() or QApplication([])
    config = Config(tmp_path)
    for name in "AB":
        (tmp_path / f"{name}.w3x").write_bytes(b"")
    config.settings.maps_dir = str(tmp_path)
    w = MainWindow(config, Engine(config, Store(":memory:"), lambda *_: None), demo=True)
    w.hosting.finish()
    app.processEvents()
    yield w
    w.close()
