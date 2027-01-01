"""MPQ extraction tests covering compression, encryption, single-unit, multi-sector, and bounds."""
from __future__ import annotations

import bz2
import lzma
import struct
import zlib

import pytest

from conftest import encrypt, w3x
from wc3host import mpq


def _pack_sector(raw: bytes, method: int) -> bytes:
    if method == 0x02:
        return b"\x02" + zlib.compress(raw)
    if method == 0x10:
        return b"\x10" + bz2.compress(raw)
    if method == 0x12:
        return b"\x12\x00" + lzma.compress(raw, format=lzma.FORMAT_ALONE)
    raise ValueError(method)


@pytest.mark.parametrize("method", [0x02, 0x10, 0x12])
def test_single_unit_compressed_files(tmp_path, method):
    payload = (b"Direct Strike map metadata! " * 200)[:4000]
    packed = _pack_sector(payload, method)
    path = tmp_path / f"m_{method}.w3x"
    path.write_bytes(w3x({"war3map.w3i": (packed, len(payload), 0x81000200)}))
    with mpq.Archive(path) as archive:
        assert archive.read("war3map.w3i") == payload


def test_encrypted_single_unit_file(tmp_path):
    name = "war3map.wts"
    payload = b"STRING 1\n{\nHello\n}\n\x00\x00\x00"[:20]  # multiple of 4 bytes for simple test encrypt
    key = mpq._hash(name, 3)
    encrypted = encrypt(payload, key)
    path = tmp_path / "enc.w3x"
    path.write_bytes(w3x({name: (encrypted, len(payload), 0x81010000)}))
    with mpq.Archive(path) as archive:
        assert archive.read(name) == payload


def test_encrypted_with_adjusted_key(tmp_path):
    name = "war3map.wts"
    payload = b"STRING 2\n{\nWorld\n}\n!"
    key = ((mpq._hash(name, 3) + 32) & 0xFFFFFFFF) ^ len(payload)
    encrypted = encrypt(payload, key)
    path = tmp_path / "enc_adj.w3x"
    path.write_bytes(w3x({name: (encrypted, len(payload), 0x81030000)}))
    with mpq.Archive(path) as archive:
        assert archive.read(name) == payload


def test_multi_sector_compressed_and_encrypted(tmp_path):
    name = "war3map.w3i"
    # Archive sector size in w3x() is 512 << 3 = 4096 bytes.
    payload = (b"A" * 4096) + (b"B" * 1500)
    s0 = _pack_sector(payload[:4096], 0x02)
    s1 = _pack_sector(payload[4096:], 0x10)
    table = struct.pack("<3I", 12, 12 + len(s0), 12 + len(s0) + len(s1))
    data = table + s0 + s1
    path = tmp_path / "multi.w3x"
    path.write_bytes(w3x({name: (data, len(payload), 0x80000200)}))
    with mpq.Archive(path) as archive:
        assert archive.read(name) == payload


def test_bad_sector_offsets_return_none(tmp_path):
    name = "war3map.w3i"
    bad_table = struct.pack("<2I", 9999, 10)
    path = tmp_path / "bad_off.w3x"
    path.write_bytes(w3x({name: (bad_table + b"x" * 20, 100, 0x80000200)}))
    with mpq.Archive(path) as archive:
        assert archive.read(name) is None


def test_unpack_bounds_bz2_and_lzma():
    big = b"Z" * 100_000
    assert len(mpq._unpack(_pack_sector(big, 0x10), 128)) == 128
    assert len(mpq._unpack(_pack_sector(big, 0x12), 128)) == 128
    with pytest.raises(ValueError, match="empty"):
        mpq._unpack(b"", 10)
