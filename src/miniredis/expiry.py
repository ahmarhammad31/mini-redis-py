"""Tracks when keys expire.

A dict holds the truth (key -> deadline) and a min-heap orders deadlines so that the
next key to expire is always at the front. Removing an item from the middle of a heap
is slow, so old heap entries stay behind and are skipped when they no longer match
the dict. This is called lazy deletion.
"""

import heapq

_MIN_HEAP_TO_REBUILD = 64


class ExpiryIndex:
    """All times are Unix timestamps in milliseconds."""

    def __init__(self) -> None:
        self._deadlines: dict[bytes, int] = {}
        self._heap: list[tuple[int, bytes]] = []

    def set(self, key: bytes, deadline: int) -> None:
        self._deadlines[key] = deadline
        heapq.heappush(self._heap, (deadline, key))
        # Refreshing one key's TTL repeatedly would otherwise grow the heap forever.
        if len(self._heap) > max(_MIN_HEAP_TO_REBUILD, 2 * len(self._deadlines)):
            self._heap = [(when, name) for name, when in self._deadlines.items()]
            heapq.heapify(self._heap)

    def get(self, key: bytes) -> int | None:
        return self._deadlines.get(key)

    def discard(self, key: bytes) -> bool:
        """Forget a key's deadline. Returns whether it had one."""
        return self._deadlines.pop(key, None) is not None

    def clear(self) -> None:
        self._deadlines.clear()
        self._heap.clear()

    def pop_due(self, now: int, limit: int) -> list[bytes]:
        """Remove and return up to `limit` keys whose deadline has passed."""
        due: list[bytes] = []
        while self._heap and self._heap[0][0] <= now and len(due) < limit:
            deadline, key = heapq.heappop(self._heap)
            if self._deadlines.get(key) == deadline:  # otherwise the entry is stale
                del self._deadlines[key]
                due.append(key)
        return due
