"""The in-memory database: keys, their values and their expiry times."""

import time
from collections import deque
from collections.abc import Callable, Iterator
from typing import TypeAlias

from miniredis.expiry import ExpiryIndex

Value: TypeAlias = bytes | deque[bytes]


class WrongTypeError(Exception):
    """A string command was used on a list, or the other way round."""


def wall_clock_ms() -> int:
    # Wall-clock time, not time.monotonic(), because deadlines must survive a restart.
    return time.time_ns() // 1_000_000


class Store:
    """Every read goes through get(), which deletes the key first if it has expired."""

    def __init__(self, clock: Callable[[], int] = wall_clock_ms) -> None:
        self.now = clock  # tests pass a fake clock so they never have to sleep
        self._data: dict[bytes, Value] = {}
        self._expiry = ExpiryIndex()

    def __len__(self) -> int:
        return len(self._data)

    def get(self, key: bytes) -> Value | None:
        deadline = self._expiry.get(key)
        if deadline is not None and deadline <= self.now():
            self.delete(key)  # lazy expiry
            return None
        return self._data.get(key)

    def get_string(self, key: bytes) -> bytes | None:
        value = self.get(key)
        if isinstance(value, deque):
            raise WrongTypeError
        return value

    def get_list(self, key: bytes) -> deque[bytes] | None:
        value = self.get(key)
        if isinstance(value, bytes):
            raise WrongTypeError
        return value

    def set(self, key: bytes, value: Value) -> None:
        """Store a value, leaving any existing deadline alone."""
        self._data[key] = value

    def delete(self, key: bytes) -> bool:
        self._expiry.discard(key)
        return self._data.pop(key, None) is not None

    def clear(self) -> None:
        self._data.clear()
        self._expiry.clear()

    def items(self) -> Iterator[tuple[bytes, Value, int | None]]:
        """Yield (key, value, deadline) for every key that hasn't expired."""
        now = self.now()
        for key, value in self._data.items():
            deadline = self._expiry.get(key)
            if deadline is None or deadline > now:
                yield key, value, deadline

    def set_deadline(self, key: bytes, deadline: int) -> None:
        self._expiry.set(key, deadline)

    def get_deadline(self, key: bytes) -> int | None:
        return self._expiry.get(key)

    def clear_deadline(self, key: bytes) -> bool:
        return self._expiry.discard(key)

    def remove_expired(self, limit: int) -> int:
        """Active expiry: delete keys that expired but that nobody has asked for."""
        due = self._expiry.pop_due(self.now(), limit)
        for key in due:
            del self._data[key]
        return len(due)
