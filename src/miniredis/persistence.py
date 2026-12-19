"""Saves the database to a binary snapshot file and loads it back.

Layout (all integers are big-endian):

    header    magic "MRDB", u16 version, u32 number of entries
    entry     u8 type, i64 deadline in ms (-1 = none), key, value
    string    u32 length, then the bytes
    list      u32 number of items, then each item as a string
    footer    u32 CRC32 of everything before it

pickle would be shorter, but loading a pickle can run arbitrary code, so a tampered
file could take over the server. This format can only ever produce bytes and lists.
"""

import os
import struct
import tempfile
import zlib
from collections import deque
from pathlib import Path

from miniredis.store import Store, Value

MAGIC = b"MRDB"
VERSION = 1
TYPE_STRING = 0
TYPE_LIST = 1
NO_DEADLINE = -1

_HEADER = struct.Struct(">4sHI")
_ENTRY = struct.Struct(">Bq")
_U32 = struct.Struct(">I")


class SnapshotError(Exception):
    """The snapshot file is damaged or isn't a snapshot."""


def dump(store: Store) -> bytes:
    body = bytearray()
    count = 0
    for key, value, deadline in store.items():
        kind = TYPE_LIST if isinstance(value, deque) else TYPE_STRING
        body += _ENTRY.pack(kind, NO_DEADLINE if deadline is None else deadline)
        _write_bytes(body, key)
        if isinstance(value, deque):
            body += _U32.pack(len(value))
            for item in value:
                _write_bytes(body, item)
        else:
            _write_bytes(body, value)
        count += 1
    content = _HEADER.pack(MAGIC, VERSION, count) + body
    return content + _U32.pack(zlib.crc32(content))


def _write_bytes(out: bytearray, data: bytes) -> None:
    out += _U32.pack(len(data))
    out += data


def parse(data: bytes) -> list[tuple[bytes, Value, int | None]]:
    """Decode a whole snapshot, or raise SnapshotError without returning anything."""
    if len(data) < _HEADER.size + _U32.size:
        raise SnapshotError("file is too short")
    content, footer = data[: -_U32.size], data[-_U32.size :]
    magic, version, count = _HEADER.unpack_from(content)
    if magic != MAGIC:
        raise SnapshotError("not a mini-redis snapshot")
    if zlib.crc32(content) != _U32.unpack(footer)[0]:
        raise SnapshotError("checksum mismatch")
    if version != VERSION:
        raise SnapshotError(f"unsupported version {version}")

    reader = _Reader(content, _HEADER.size)
    entries: list[tuple[bytes, Value, int | None]] = []
    for _ in range(count):
        kind, deadline = reader.unpack(_ENTRY)
        key = reader.read_bytes()
        value: Value
        if kind == TYPE_STRING:
            value = reader.read_bytes()
        elif kind == TYPE_LIST:
            value = deque(reader.read_bytes() for _ in range(reader.unpack(_U32)[0]))
        else:
            raise SnapshotError(f"unknown value type {kind}")
        entries.append((key, value, None if deadline == NO_DEADLINE else deadline))
    if reader.pos != len(content):
        raise SnapshotError("unexpected data after the last entry")
    return entries


class _Reader:
    """Reads fields in order and refuses to run past the end of the data."""

    def __init__(self, data: bytes, pos: int) -> None:
        self._data = data
        self.pos = pos

    def unpack(self, layout: struct.Struct) -> tuple[int, ...]:
        return layout.unpack(self._take(layout.size))

    def read_bytes(self) -> bytes:
        return self._take(self.unpack(_U32)[0])

    def _take(self, size: int) -> bytes:
        end = self.pos + size
        if end > len(self._data):
            raise SnapshotError("unexpected end of file")
        chunk = self._data[self.pos : end]
        self.pos = end
        return chunk


def save(store: Store, path: Path) -> None:
    """Write a snapshot so that a crash leaves either the old file or the new one."""
    data = dump(store)
    # The temp file must be in the same folder: os.replace() is only atomic
    # within one filesystem.
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())  # force it to disk before the rename makes it live
        os.replace(temp_name, path)
    except BaseException:
        os.unlink(temp_name)
        raise


def load(store: Store, path: Path) -> int:
    """Load a snapshot into the store and return how many keys are now in it."""
    now = store.now()
    for key, value, deadline in parse(path.read_bytes()):
        if deadline is not None and deadline <= now:
            continue  # it expired while the server was off
        store.set(key, value)
        if deadline is not None:
            store.set_deadline(key, deadline)
    return len(store)


def load_or_quarantine(store: Store, path: Path) -> str:
    """Load the snapshot if there is one, and return a message describing what happened.

    A damaged file is renamed, not deleted, and the server starts empty. Leaving it in
    place would let the next SAVE overwrite data that might still be recoverable.
    """
    try:
        count = load(store, path)
    except FileNotFoundError:
        return f"no snapshot at {path}, starting empty"
    except SnapshotError as error:
        quarantine = path.with_name(f"{path.name}.corrupt-{store.now()}")
        os.replace(path, quarantine)
        return f"WARNING: snapshot is damaged ({error}); moved to {quarantine}, starting empty"
    return f"loaded {count} keys from {path}"
