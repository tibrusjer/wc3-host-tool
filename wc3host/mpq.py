"""Just enough of the MPQ archive format to read small files out of a map."""
from __future__ import annotations

import bz2
import lzma
import struct
import zlib
from pathlib import Path

MAX_FILE = 8 * 1024 * 1024
_MASK = 0xFFFFFFFF


def _table() -> list[int]:
    table, seed = [0] * 0x500, 0x00100001
    for i in range(0x100):
        for j in range(i, i + 0x500, 0x100):
            seed = (seed * 125 + 3) % 0x2AAAAB
            high = (seed & 0xFFFF) << 16
            seed = (seed * 125 + 3) % 0x2AAAAB
            table[j] = high | (seed & 0xFFFF)
    return table


_CRYPT = _table()


def _hash(text: str, kind: int) -> int:
    a, b = 0x7FED7FED, 0xEEEEEEEE
    for c in text.upper().replace("/", "\\").encode():
        a = _CRYPT[(kind << 8) + c] ^ ((a + b) & _MASK)
        b = (c + a + b + (b << 5) + 3) & _MASK
    return a


def _decrypt(data: bytes, key: int) -> bytes:
    count, b, out = len(data) // 4, 0xEEEEEEEE, []
    for value in struct.unpack_from(f"<{count}I", data):
        b = (b + _CRYPT[0x400 + (key & 0xFF)]) & _MASK
        value ^= (key + b) & _MASK
        key = (((~key << 21) + 0x11111111) | (key >> 11)) & _MASK
        b = (value + b + (b << 5) + 3) & _MASK
        out.append(value)
    return struct.pack(f"<{count}I", *out) + data[count * 4:]


def _unpack(data: bytes, size: int) -> bytes:
    if len(data) >= size:
        return data[:size]
    if not data:
        raise ValueError("empty")
    method, body = data[0], data[1:]
    if method == 0x02:
        return zlib.decompressobj().decompress(body, size)
    if method == 0x10:
        return bz2.BZ2Decompressor().decompress(body, max_length=size)
    if method == 0x12:
        # one zero byte, 5 bytes of properties, 8 bytes of size, then raw LZMA
        return lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(body[1:], max_length=size)
    raise ValueError(f"unsupported compression {method:#x}")


class Archive:
    """Raises ValueError or OSError when the file is not a readable archive."""

    def __init__(self, path: Path):
        self._file = open(path, "rb")
        try:
            self._open()
        except (struct.error, IndexError) as error:
            self._file.close()
            raise ValueError(f"damaged archive: {error}") from error
        except ValueError:
            self._file.close()
            raise

    def __enter__(self) -> "Archive":
        return self

    def __exit__(self, *_exc) -> None:
        self._file.close()

    def _at(self, offset: int, size: int) -> bytes:
        self._file.seek(offset)
        return self._file.read(size)

    def _open(self) -> None:
        end = self._file.seek(0, 2)
        for base in range(0, min(end, 1 << 20), 512):
            head = self._at(base, 32)
            if head[:4] == b"MPQ\x1a":
                break
        else:
            raise ValueError("no archive found")
        (_size, _length, _version, shift, hashes, blocks, hash_count,
         block_count) = struct.unpack_from("<IIHHIIII", head, 4)
        if hash_count > 1 << 18 or hash_count & (hash_count - 1) or not hash_count:
            raise ValueError("odd hash table")
        self._base, self._sector, self._hash_count = base, 512 << (shift & 15), hash_count
        raw = self._at((base + hashes) & _MASK, hash_count * 16)
        self._hashes = _decrypt(raw, _hash("(hash table)", 3))
        raw = self._at((base + blocks) & _MASK, min(block_count, 1 << 18) * 16)
        self._blocks = _decrypt(raw, _hash("(block table)", 3))

    def read(self, name: str) -> bytes | None:
        """A file's contents, or None when it is missing or cannot be unpacked."""
        try:
            return self._read(name)
        except (struct.error, IndexError, ValueError, EOFError, zlib.error, lzma.LZMAError, OSError):
            return None

    def _read(self, name: str) -> bytes | None:
        want, start = (_hash(name, 1), _hash(name, 2)), _hash(name, 0)
        for i in range(self._hash_count):
            at = ((start + i) % self._hash_count) * 16
            a, b, _locale, block = struct.unpack_from("<IIII", self._hashes, at)
            if block == 0xFFFFFFFF:
                return None  # never used: the end of the chain
            if (a, b) == want and (block & 0x0FFFFFFF) * 16 < len(self._blocks):
                return self._extract(name, block & 0x0FFFFFFF)
        return None

    def _extract(self, name: str, block: int) -> bytes:
        offset, packed, size, flags = struct.unpack_from("<4I", self._blocks, block * 16)
        if size > MAX_FILE or packed > MAX_FILE:
            raise ValueError("too large")
        data = self._at((self._base + offset) & _MASK, packed)
        key = None
        if flags & 0x00010000:
            key = _hash(name.replace("/", "\\").rsplit("\\", 1)[-1], 3)
            if flags & 0x00020000:
                key = ((key + offset) & _MASK) ^ size
        if flags & 0x01000000:  # stored in one piece
            data = _decrypt(data, key) if key is not None else data
            return _unpack(data, size) if flags & 0x200 else data[:size]
        count = -(-size // self._sector)
        if not flags & 0x200:
            if flags & 0x100:
                raise ValueError("unsupported compression")
            pieces = [data[i * self._sector:(i + 1) * self._sector] for i in range(count)]
            return b"".join(_decrypt(p, key + i & _MASK) if key is not None else p
                            for i, p in enumerate(pieces))[:size]
        table = data[:(count + 1) * 4]
        if key is not None:
            table = _decrypt(table, key - 1 & _MASK)
        offsets = struct.unpack(f"<{count + 1}I", table)
        out = []
        for i in range(count):
            start, end = offsets[i], offsets[i + 1]
            if not 0 <= start <= end <= len(data):
                raise ValueError("bad sector offsets")
            piece = data[start:end]
            if key is not None:
                piece = _decrypt(piece, key + i & _MASK)
            out.append(_unpack(piece, min(self._sector, size - i * self._sector)))
        return b"".join(out)
