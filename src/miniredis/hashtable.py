"""A hash table built from lists, using separate chaining.

The server itself uses Python's dict, which is faster because it is written in C
(see bench/results.md). This class shows how such a table works.
"""

from collections.abc import Hashable, Iterator, MutableMapping
from typing import Generic, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")

MIN_BUCKETS = 8
MAX_LOAD_FACTOR = 1.0  # average number of entries per bucket


class _Entry(Generic[K, V]):
    """One key-value pair. The hash is stored so that resizing never recomputes it."""

    __slots__ = ("hash", "key", "value")

    def __init__(self, hash_: int, key: K, value: V) -> None:
        self.hash = hash_
        self.key = key
        self.value = value


class HashTable(MutableMapping[K, V]):
    """Lookup, insert and delete take O(1) time on average, and O(n) if every key collides.

    MutableMapping supplies get(), pop(), items(), `in` and so on from the five
    methods below. As with dict, don't add or remove keys while iterating.
    """

    def __init__(self) -> None:
        self._buckets: list[list[_Entry[K, V]]] = [[] for _ in range(MIN_BUCKETS)]
        self._size = 0

    def __len__(self) -> int:
        return self._size

    def __iter__(self) -> Iterator[K]:
        for bucket in self._buckets:
            for entry in bucket:
                yield entry.key

    def __getitem__(self, key: K) -> V:
        hash_ = hash(key)
        for entry in self._bucket_for(hash_):
            if entry.hash == hash_ and entry.key == key:
                return entry.value
        raise KeyError(key)

    def __setitem__(self, key: K, value: V) -> None:
        hash_ = hash(key)
        bucket = self._bucket_for(hash_)
        for entry in bucket:
            if entry.hash == hash_ and entry.key == key:
                entry.value = value
                return
        bucket.append(_Entry(hash_, key, value))
        self._size += 1
        if self._size > len(self._buckets) * MAX_LOAD_FACTOR:
            self._resize(len(self._buckets) * 2)

    def __delitem__(self, key: K) -> None:
        hash_ = hash(key)
        bucket = self._bucket_for(hash_)
        for index, entry in enumerate(bucket):
            if entry.hash == hash_ and entry.key == key:
                bucket[index] = bucket[-1]  # order within a bucket doesn't matter
                bucket.pop()
                self._size -= 1
                return
        raise KeyError(key)

    def _bucket_for(self, hash_: int) -> list[_Entry[K, V]]:
        # The bucket count is a power of two, so this equals hash_ % len(self._buckets).
        return self._buckets[hash_ & (len(self._buckets) - 1)]

    def _resize(self, bucket_count: int) -> None:
        """Move every entry to a bigger table. O(n), but rare enough to average O(1)."""
        old_buckets = self._buckets
        self._buckets = [[] for _ in range(bucket_count)]
        for bucket in old_buckets:
            for entry in bucket:
                self._bucket_for(entry.hash).append(entry)
