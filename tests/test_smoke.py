import os
import re
import signal
import socket
import subprocess
import sys
from pathlib import Path

import pytest
import redis

import miniredis
from miniredis.__main__ import main, parse_args


def test_version_is_set() -> None:
    assert miniredis.__version__ == "0.1.0"


def test_defaults() -> None:
    args = parse_args([])
    assert (args.host, args.port, args.engine) == ("127.0.0.1", 6380, "selectors")


def test_accepts_port_and_host() -> None:
    args = parse_args(["--port", "1234", "--host", "0.0.0.0"])
    assert (args.host, args.port) == ("0.0.0.0", 1234)


@pytest.mark.parametrize("port", ["abc", "-1", "65536"])
def test_rejects_bad_port(port: str) -> None:
    with pytest.raises(SystemExit):
        parse_args([f"--port={port}"])


def test_port_in_use_gives_a_clear_error(tmp_path: Path) -> None:
    with socket.create_server(("127.0.0.1", 0)) as taken:
        port = str(taken.getsockname()[1])
        with pytest.raises(SystemExit, match="cannot start"):
            main(["--port", port, "--snapshot", str(tmp_path / "dump.mrdb")])


def start(snapshot: Path, engine: str) -> tuple[subprocess.Popen[str], redis.Redis, str]:
    process = subprocess.Popen(
        [sys.executable, "-m", "miniredis", "--port=0", f"--snapshot={snapshot}"]
        + [f"--engine={engine}"],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    output = ""
    for line in process.stdout:
        output += line
        if match := re.search(r"listening on 127\.0\.0\.1:(\d+)", line):
            return process, redis.Redis(port=int(match[1]), protocol=2), output
    raise AssertionError(f"server did not start: {output}")


@pytest.mark.parametrize("engine", ["selectors", "asyncio"])
@pytest.mark.parametrize("signum", [signal.SIGINT, signal.SIGTERM])
def test_data_survives_a_real_restart(tmp_path: Path, engine: str, signum: int) -> None:
    snapshot = tmp_path / "dump.mrdb"
    process, client, _ = start(snapshot, engine)
    try:
        client.set("name", "ali")
        client.rpush("list", "a", "b")
        assert client.execute_command("SAVE")
        os.kill(process.pid, signum)  # while a client is still connected
        assert process.wait(timeout=5) == 0
    finally:
        process.kill()
        process.communicate()

    process, client, output = start(snapshot, engine)
    try:
        assert "loaded 2 keys" in output
        assert client.get("name") == b"ali"
        assert client.lrange("list", 0, -1) == [b"a", b"b"]
    finally:
        process.kill()
        process.communicate()
