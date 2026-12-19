"""Tests against a live server. Each one runs on both the selectors and asyncio engines."""

import shutil
import socket
import struct
import subprocess
import threading
import time
from collections.abc import Iterator

import pytest
import redis

from miniredis.server import MAX_PENDING_OUTPUT


@pytest.fixture
def client(port: int) -> Iterator[redis.Redis]:
    with redis.Redis(port=port, protocol=2, socket_timeout=5) as connection:
        yield connection


def connect(port: int) -> socket.socket:
    return socket.create_connection(("127.0.0.1", port), timeout=5)


def read_exactly(sock: socket.socket, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(min(65536, size - len(data)))
        assert chunk, "server closed the connection early"
        data += chunk
    return bytes(data)


def test_python_client(client: redis.Redis) -> None:
    assert client.ping()
    assert client.set("name", "ali", ex=100)
    assert client.get("name") == b"ali"
    assert client.ttl("name") == 100
    assert client.incr("n") == 1
    assert client.rpush("l", "a", "b") == 2
    assert client.lrange("l", 0, -1) == [b"a", b"b"]
    with pytest.raises(redis.ResponseError, match="WRONGTYPE"):
        client.get("l")


def test_pipeline(client: redis.Redis) -> None:
    pipe = client.pipeline(transaction=False)
    for i in range(1000):
        pipe.set(f"k{i}", i)
    assert all(pipe.execute())
    assert client.dbsize() == 1000


def test_large_value(client: redis.Redis) -> None:
    value = b"x" * (5 * 1024 * 1024)
    client.set("big", value)
    assert client.get("big") == value


def test_keys_expire_without_being_read(client: redis.Redis) -> None:
    for i in range(2500):  # more than two sweep batches
        client.set(f"k{i}", 1, px=1)
    deadline = time.monotonic() + 5
    while client.dbsize() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert client.dbsize() == 0


def test_idle_client_does_not_block_others(port: int) -> None:
    with connect(port) as idle, connect(port) as active:
        idle.sendall(b"*1\r\n$4\r\nPI")
        active.sendall(b"PING\r\n")
        assert read_exactly(active, 7) == b"+PONG\r\n"
        idle.sendall(b"NG\r\n")
        assert read_exactly(idle, 7) == b"+PONG\r\n"


def test_concurrent_increments(port: int) -> None:
    def work() -> None:
        with redis.Redis(port=port, protocol=2) as connection:
            for _ in range(100):
                connection.incr("n")

    threads = [threading.Thread(target=work) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    with redis.Redis(port=port, protocol=2) as connection:
        assert connection.get("n") == b"2000"


def test_server_survives_a_connection_reset(port: int) -> None:
    sock = connect(port)
    # With a linger time of zero, close() sends RST instead of a normal goodbye.
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    sock.sendall(b"PING\r\n" * 100)
    sock.close()
    with connect(port) as other:
        other.sendall(b"PING\r\n")
        assert read_exactly(other, 7) == b"+PONG\r\n"


@pytest.mark.parametrize(
    ("request_", "reply"),
    [
        (b"*1\r\n$4\r\nQUIT\r\n*1\r\n$4\r\nPING\r\n", b"+OK\r\n"),
        (b"*1\r\n!bad\r\n", b"-ERR Protocol error: expected '$'\r\n"),
    ],
)
def test_connection_closes_after(port: int, request_: bytes, reply: bytes) -> None:
    with connect(port) as sock:
        sock.sendall(request_)
        assert read_exactly(sock, len(reply)) == reply
        assert sock.recv(1) == b""


def test_replies_still_arrive_after_the_client_stops_sending(port: int) -> None:
    with connect(port) as sock:
        sock.sendall(b"PING\r\n")
        sock.shutdown(socket.SHUT_WR)
        assert read_exactly(sock, 7) == b"+PONG\r\n"
        assert sock.recv(1) == b""


def test_slow_reader_gets_everything_and_blocks_nobody(port: int) -> None:
    value = b"x" * MAX_PENDING_OUTPUT
    with connect(port) as slow, connect(port) as other:
        slow.sendall(b"*3\r\n$3\r\nSET\r\n$1\r\nk\r\n$%d\r\n%b\r\n" % (len(value), value))
        assert read_exactly(slow, 5) == b"+OK\r\n"
        slow.sendall(b"GET k\r\n" * 20)  # 20 MB of replies that it doesn't read yet
        other.sendall(b"PING\r\n")
        assert read_exactly(other, 7) == b"+PONG\r\n"
        expected = b"$%d\r\n%b\r\n" % (len(value), value)
        assert read_exactly(slow, 20 * len(expected)) == expected * 20


@pytest.mark.skipif(shutil.which("redis-cli") is None, reason="redis-cli is not installed")
def test_official_redis_cli(port: int) -> None:
    def cli(*args: str) -> str:
        command = ["redis-cli", "-p", str(port), "--no-raw", *args]
        return subprocess.run(command, capture_output=True, text=True, timeout=10).stdout.strip()

    assert cli("PING") == "PONG"
    assert cli("SET", "name", "ali") == "OK"
    assert cli("GET", "name") == '"ali"'
    assert cli("GET", "missing") == "(nil)"
    assert cli("INCR", "n") == "(integer) 1"
    assert cli("RPUSH", "l", "a", "b") == "(integer) 2"
    assert cli("LRANGE", "l", "0", "-1") == '1) "a"\n2) "b"'
    assert cli("INCR", "name") == "(error) ERR value is not an integer or out of range"
