import pytest
from conftest import Client, FakeClock

from miniredis.commands import COMMANDS, NOT_AN_INTEGER, SYNTAX_ERROR, WRONG_TYPE, Command
from miniredis.expiry import ExpiryIndex
from miniredis.resp import OK, ErrorReply, NullArray, SimpleString


def test_ping_and_echo(run: Client) -> None:
    assert run("ping") == SimpleString("PONG")
    assert run("PING hi") == b"hi"
    assert run("ECHO hi") == b"hi"


def test_unknown_command_and_wrong_argument_count(run: Client) -> None:
    assert run("NOPE") == ErrorReply("ERR unknown command 'NOPE'")
    expected = ErrorReply("ERR wrong number of arguments for 'get' command")
    assert run("GET") == run("GET a b") == expected


def test_a_bug_in_a_command_becomes_an_error_reply(
    run: Client, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: object) -> None:
        raise ZeroDivisionError

    monkeypatch.setitem(COMMANDS, b"PING", Command(broken, 0, 0))
    assert run("PING") == ErrorReply("ERR internal error")


def test_hello_only_accepts_protocol_2(run: Client) -> None:
    assert isinstance(run("HELLO 2"), list)
    assert isinstance(run("HELLO 3"), ErrorReply)
    assert run("HELLO 2 EXTRA") == ErrorReply(SYNTAX_ERROR)


def test_config_get(run: Client) -> None:
    assert run("CONFIG GET save unknown") == [b"save", b""]
    assert isinstance(run("CONFIG SET save x"), ErrorReply)


# --- Strings and keys --------------------------------------------------------


def test_set_get_del_exists(run: Client) -> None:
    assert run("GET a") is None
    assert run("SET a 1") == OK
    assert run("GET a") == b"1"
    assert run("EXISTS a a missing") == 2
    assert run("DEL a a missing") == 1
    assert run("GET a") is None


def test_set_conditions(run: Client) -> None:
    assert run("SET a 1 XX") is None
    assert run("SET a 1 NX") == OK
    assert run("SET a 2 NX") is None
    assert run("SET a 3 xx") == OK
    assert run("GET a") == b"3"


@pytest.mark.parametrize(
    "options", ["BAD", "EX", "NX XX", "EX 5 PX 5", "EX 5 KEEPTTL", "KEEPTTL EX 5"]
)
def test_set_syntax_errors(run: Client, options: str) -> None:
    assert run(f"SET a 1 {options}") == ErrorReply(SYNTAX_ERROR)
    assert run("EXISTS a") == 0


def test_counters(run: Client) -> None:
    assert run("INCR n") == 1
    assert run("INCRBY n 10") == 11
    assert run("DECR n") == 10
    assert run("DECRBY n 15") == -5
    assert run("GET n") == b"-5"


def test_counter_errors(run: Client) -> None:
    run("SET a hello")
    assert run("INCR a") == ErrorReply(NOT_AN_INTEGER)
    assert run("INCRBY n 1.5") == ErrorReply(NOT_AN_INTEGER)
    run("SET n 9223372036854775807")
    assert run("INCR n") == ErrorReply("ERR increment or decrement would overflow")
    assert run("GET n") == b"9223372036854775807"


def test_incr_keeps_the_ttl(run: Client) -> None:
    run("SET n 1 EX 10")
    run("INCR n")
    assert run("TTL n") == 10


@pytest.mark.parametrize(
    ("pattern", "expected"),
    [
        ("*", ["hallo", "hello", "hxllo", "h*llo", "a.b"]),
        ("h?llo", ["hallo", "hello", "hxllo", "h*llo"]),
        ("h[ae]llo", ["hallo", "hello"]),
        ("h[a-e]llo", ["hallo", "hello"]),
        ("h[^ae]llo", ["hxllo", "h*llo"]),
        (r"h\*llo", ["h*llo"]),
        ("a.b", ["a.b"]),
        ("a?b**", ["a.b"]),
        ("h[]llo", []),
        ("h[^]llo", ["hallo", "hello", "hxllo", "h*llo"]),
        ("h[allo", []),
        ("hell", []),
    ],
)
def test_keys(run: Client, pattern: str, expected: list[str]) -> None:
    for key in ["hallo", "hello", "hxllo", "h*llo", "a.b"]:
        run(f"SET {key} 1")
    reply = run(f"KEYS {pattern}")
    assert isinstance(reply, list)
    assert sorted(reply) == sorted(key.encode() for key in expected)


def test_keys_with_an_invalid_range(run: Client) -> None:
    assert run("KEYS [z-a]") == ErrorReply("ERR invalid pattern")


def test_type_dbsize_flushall(run: Client) -> None:
    run("SET s 1")
    run("RPUSH l 1")
    assert run("TYPE s") == SimpleString("string")
    assert run("TYPE l") == SimpleString("list")
    assert run("TYPE x") == SimpleString("none")
    assert run("DBSIZE") == 2
    assert run("FLUSHALL WRONG") == ErrorReply(SYNTAX_ERROR)
    assert run("FLUSHALL") == OK
    assert run("DBSIZE") == 0


# --- Expiry ------------------------------------------------------------------


def test_ttl_and_lazy_expiry(run: Client, clock: FakeClock) -> None:
    run("SET a 1 EX 10")
    assert (run("TTL a"), run("PTTL a")) == (10, 10_000)
    clock.advance(9.999)
    assert run("GET a") == b"1"
    clock.advance(0.001)
    assert run("KEYS *") == []
    assert run("DEL a") == 0
    assert run("GET a") is None
    assert run("TTL a") == -2


def test_expire_and_persist(run: Client) -> None:
    assert run("EXPIRE a 10") == 0
    run("SET a 1")
    assert run("TTL a") == -1
    assert run("PERSIST a") == 0
    assert run("EXPIRE a 10") == 1
    assert run("PERSIST a") == 1
    assert run("TTL a") == -1
    assert run("EXPIRE a 0") == 1
    assert run("EXISTS a") == 0


def test_set_replaces_the_ttl_unless_told_otherwise(run: Client) -> None:
    run("SET a 1 PX 5000")
    run("SET a 2 KEEPTTL")
    assert run("TTL a") == 5
    run("SET a 3")
    assert run("TTL a") == -1


def test_keepttl_ignores_an_already_expired_key(run: Client, clock: FakeClock) -> None:
    run("SET a 1 EX 1")
    clock.advance(2)
    run("SET a 2 KEEPTTL")
    assert (run("GET a"), run("TTL a")) == (b"2", -1)


def test_invalid_expire_times(run: Client) -> None:
    expected = ErrorReply("ERR invalid expire time in 'set' command")
    assert run("SET a 1 EX 0") == run("SET a 1 EX 9223372036854775807") == expected
    assert run("SET a 1 EX x") == ErrorReply(NOT_AN_INTEGER)
    run("SET a 1")
    assert isinstance(run("EXPIRE a 9223372036854775807"), ErrorReply)


def test_active_expiry_works_in_batches(run: Client, clock: FakeClock) -> None:
    for i in range(5):
        run(f"SET k{i} 1 EX 1")
    run("SET refreshed 1 EX 1")
    run("EXPIRE refreshed 100")
    run("SET forever 1")
    clock.advance(1)
    store = run.ctx.store
    assert (store.remove_expired(3), len(store)) == (3, 4)
    assert (store.remove_expired(3), len(store)) == (2, 2)
    assert run("TTL refreshed") == 99


def test_a_recreated_key_is_not_removed_by_its_old_deadline(run: Client, clock: FakeClock) -> None:
    run("SET a 1 EX 1")
    run("DEL a")
    run("SET a 2")
    clock.advance(5)
    assert run.ctx.store.remove_expired(10) == 0
    assert run("GET a") == b"2"


def test_refreshing_a_ttl_does_not_grow_the_heap_forever() -> None:
    index = ExpiryIndex()
    for deadline in range(10_000):
        index.set(b"key", deadline)
    assert len(index._heap) <= 65
    assert index.pop_due(10_000, 10) == [b"key"]


# --- Lists -------------------------------------------------------------------


def test_push_pop_and_length(run: Client) -> None:
    assert run("RPUSH l b c") == 2
    assert run("LPUSH l a z") == 4
    assert run("LRANGE l 0 -1") == [b"z", b"a", b"b", b"c"]
    assert (run("LPOP l"), run("RPOP l"), run("LLEN l")) == (b"z", b"c", 2)
    assert run("RPOP l 5") == [b"b", b"a"]
    assert (run("EXISTS l"), run("LLEN l")) == (0, 0)


def test_pop_edge_cases(run: Client) -> None:
    assert run("LPOP x") is None
    assert run("LPOP x 2") == NullArray()
    run("RPUSH l a")
    assert run("LPOP l 0") == []
    assert isinstance(run("LPOP l -1"), ErrorReply)


@pytest.mark.parametrize(
    ("start", "stop", "expected"),
    [
        (0, 0, b"a"),
        (1, 2, b"bc"),
        (-2, -1, b"de"),
        (0, 99, b"abcde"),
        (-99, 1, b"ab"),
        (3, 1, b""),
        (9, 10, b""),
        (0, -99, b""),
    ],
)
def test_lrange(run: Client, start: int, stop: int, expected: bytes) -> None:
    run("RPUSH l a b c d e")
    reply = run(f"LRANGE l {start} {stop}")
    assert isinstance(reply, list)
    assert b"".join(reply) == expected  # type: ignore[arg-type]
    assert run("LRANGE missing 0 -1") == []


def test_wrong_types(run: Client) -> None:
    run("SET s 1")
    run("RPUSH l 1")
    for line in ["GET l", "INCR l", "LPUSH s 1", "LPOP s", "LLEN s", "LRANGE s 0 1"]:
        assert run(line) == ErrorReply(WRONG_TYPE), line
    assert run("SET l now-a-string") == OK
