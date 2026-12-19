import os
import struct
import zlib
from pathlib import Path

import pytest
from conftest import Client, FakeClock

from miniredis import persistence
from miniredis.persistence import SnapshotError
from miniredis.resp import OK, ErrorReply
from miniredis.store import Store


def with_checksum(content: bytes) -> bytes:
    return content + struct.pack(">I", zlib.crc32(content))


def test_round_trip(run: Client, clock: FakeClock) -> None:
    store = run.ctx.store
    store.set(b"binary\r\n\x00", bytes(range(256)))
    store.set(b"empty", b"")
    run("RPUSH list a b c")
    run("SET soon 1 EX 5")
    run("SET later 1 EX 100")
    assert run("SAVE") == OK

    clock.advance(10)
    loaded = Store(clock)
    assert persistence.load(loaded, run.ctx.snapshot_path) == 4
    assert loaded.get(b"binary\r\n\x00") == bytes(range(256))
    assert loaded.get(b"empty") == b""
    assert loaded.get_list(b"list") == store.get_list(b"list")
    assert loaded.get(b"soon") is None
    assert loaded.get_deadline(b"later") == store.get_deadline(b"later")


def test_every_truncation_and_flipped_byte_is_detected(run: Client) -> None:
    run("SET name ali EX 5")
    run("RPUSH list a b")
    data = persistence.dump(run.ctx.store)
    assert len(persistence.parse(data)) == 2
    for i in range(len(data)):
        with pytest.raises(SnapshotError):
            persistence.parse(data[:i])
        with pytest.raises(SnapshotError):
            persistence.parse(data[:i] + bytes([data[i] ^ 0xFF]) + data[i + 1 :])


@pytest.mark.parametrize(
    "content",
    [
        struct.pack(">4sHI", b"MRDB", 99, 0),
        struct.pack(">4sHI", b"MRDB", 1, 5),
        struct.pack(">4sHI", b"MRDB", 1, 0) + b"extra",
        struct.pack(">4sHIBqII", b"MRDB", 1, 1, 7, -1, 0, 0),
        struct.pack(">4sHIBqI", b"MRDB", 1, 1, 0, -1, 2**32 - 1),
    ],
)
def test_bad_structure_with_a_valid_checksum(content: bytes) -> None:
    with pytest.raises(SnapshotError):
        persistence.parse(with_checksum(content))


def test_damaged_file_is_moved_aside(tmp_path: Path) -> None:
    path = tmp_path / "dump.mrdb"
    path.write_bytes(b"this is not a snapshot")
    store = Store()
    assert "damaged" in persistence.load_or_quarantine(store, path)
    assert len(store) == 0
    assert not path.exists()
    [moved] = tmp_path.glob("dump.mrdb.corrupt-*")
    assert moved.read_bytes() == b"this is not a snapshot"


def test_missing_file_is_fine(tmp_path: Path) -> None:
    assert "starting empty" in persistence.load_or_quarantine(Store(), tmp_path / "none")


def test_failed_save_keeps_the_old_file(run: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    run("SET a 1")
    run("SAVE")
    before = run.ctx.snapshot_path.read_bytes()

    def disk_full(fd: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", disk_full)
    run("SET a 2")
    assert run("SAVE") == ErrorReply("ERR could not save: No space left on device")
    assert run.ctx.snapshot_path.read_bytes() == before
    assert os.listdir(run.ctx.snapshot_path.parent) == ["dump.mrdb"]  # no temp file left
