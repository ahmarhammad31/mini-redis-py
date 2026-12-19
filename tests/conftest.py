import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from miniredis.__main__ import ENGINES
from miniredis.commands import Context, execute
from miniredis.resp import Reply
from miniredis.server import create_listener
from miniredis.store import Store


class FakeClock:
    """Time that only moves when a test says so."""

    def __init__(self) -> None:
        self.ms = 1_000_000

    def __call__(self) -> int:
        return self.ms

    def advance(self, seconds: float) -> None:
        self.ms += int(seconds * 1000)


class Client:
    """Runs commands directly, without a network."""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx

    def __call__(self, line: str) -> Reply:
        return execute(self.ctx, line.encode().split())


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def run(clock: FakeClock, tmp_path: Path) -> Client:
    return Client(Context(Store(clock), tmp_path / "dump.mrdb"))


@pytest.fixture(params=sorted(ENGINES))
def port(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[int]:
    """A live server on a free port. Each test that uses this runs once per engine."""
    listener = create_listener("127.0.0.1", 0)
    server = ENGINES[request.param](listener, Context(Store(), tmp_path / "dump.mrdb"))
    number: int = listener.getsockname()[1]
    thread = threading.Thread(target=server.run)
    thread.start()
    yield number
    server.stop()
    thread.join(timeout=5)
    assert not thread.is_alive(), "server did not stop"
