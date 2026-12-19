import random

import pytest

from miniredis.hashtable import MIN_BUCKETS, HashTable


class Colliding:
    """Every instance has the same hash, so they all land in one bucket."""

    def __init__(self, name: str) -> None:
        self.name = name

    def __hash__(self) -> int:
        return 1

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Colliding) and self.name == other.name


def test_set_get_overwrite_delete() -> None:
    table: HashTable[str, int] = HashTable()
    table["a"] = 1
    table["a"] = 2
    assert (table["a"], len(table), "a" in table) == (2, 1, True)
    del table["a"]
    assert (len(table), "a" in table) == (0, False)


def test_missing_keys_raise() -> None:
    table: HashTable[str, int] = HashTable()
    with pytest.raises(KeyError):
        table["a"]
    with pytest.raises(KeyError):
        del table["a"]


def test_resize_keeps_every_entry() -> None:
    table: HashTable[int, int] = HashTable()
    for i in range(1000):
        table[i] = i * i
    assert len(table._buckets) > MIN_BUCKETS
    assert len(table._buckets) >= len(table)
    assert dict(table) == {i: i * i for i in range(1000)}


def test_colliding_keys_stay_separate() -> None:
    table: HashTable[Colliding, int] = HashTable()
    for i in range(20):
        table[Colliding(str(i))] = i
    del table[Colliding("0")]
    assert sorted(table.values()) == list(range(1, 20))
    assert table[Colliding("19")] == 19


def test_behaves_like_dict_under_random_operations() -> None:
    rng = random.Random(42)
    table: HashTable[int, int] = HashTable()
    expected: dict[int, int] = {}
    for step in range(20_000):
        key = rng.randrange(500)
        if rng.random() < 0.4:
            assert table.pop(key, None) == expected.pop(key, None)
        else:
            table[key] = expected[key] = step
    assert dict(table) == expected
    assert len(table) == len(expected)
