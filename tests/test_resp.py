import pytest

from miniredis.resp import (
    MAX_LINE,
    OK,
    ErrorReply,
    NullArray,
    ProtocolError,
    Reply,
    RequestParser,
    encode,
    parse_int64,
)

SET = b"*3\r\n$3\r\nSET\r\n$4\r\nname\r\n$3\r\nali\r\n"


def parse_all(*chunks: bytes) -> list[list[bytes]]:
    parser = RequestParser()
    commands = []
    for chunk in chunks:
        parser.feed(chunk)
        while (command := parser.next_command()) is not None:
            commands.append(command)
    return commands


def test_one_command() -> None:
    assert parse_all(SET) == [[b"SET", b"name", b"ali"]]


@pytest.mark.parametrize("split", range(1, len(SET)))
def test_command_split_at_every_position(split: int) -> None:
    assert parse_all(SET[:split], SET[split:]) == [[b"SET", b"name", b"ali"]]


def test_command_arriving_one_byte_at_a_time() -> None:
    assert parse_all(*[bytes([byte]) for byte in SET * 2]) == [[b"SET", b"name", b"ali"]] * 2


def test_pipelined_commands_plus_a_partial_one() -> None:
    parser = RequestParser()
    parser.feed(SET + SET + SET[:10])
    assert parser.next_command() is not None
    assert parser.next_command() is not None
    assert parser.next_command() is None
    parser.feed(SET[10:])
    assert parser.next_command() == [b"SET", b"name", b"ali"]


def test_values_may_contain_any_bytes() -> None:
    value = b"\r\n$3\r\n\x00\xff"
    assert parse_all(b"*2\r\n$4\r\nECHO\r\n$%d\r\n%b\r\n" % (len(value), value)) == [
        [b"ECHO", value]
    ]


def test_empty_bulk_string() -> None:
    assert parse_all(b"*2\r\n$4\r\nECHO\r\n$0\r\n\r\n") == [[b"ECHO", b""]]


def test_inline_commands_and_blank_lines() -> None:
    assert parse_all(b"\r\nPING\r\n*0\r\n*-1\r\nSET a  b\n") == [[b"PING"], [b"SET", b"a", b"b"]]


@pytest.mark.parametrize(
    "data",
    [
        b"*x\r\n",
        b"*99999999999\r\n",
        b"*1\r\n:5\r\n",
        b"*1\r\n\r\n",
        b"*1\r\n$-1\r\n",
        b"*1\r\n$9999999999\r\n",
        b"*1\r\n$1_0\r\n",
        b"*1\r\n$4\r\nPINGxx",
        b"a" * (MAX_LINE + 1),
        b"a" * (MAX_LINE + 1) + b"\n",
    ],
)
def test_invalid_input(data: bytes) -> None:
    with pytest.raises(ProtocolError):
        parse_all(data)


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (OK, b"+OK\r\n"),
        (ErrorReply("ERR bad\r\nthing"), b"-ERR bad  thing\r\n"),
        (-5, b":-5\r\n"),
        (b"hi\r\n", b"$4\r\nhi\r\n\r\n"),
        (b"", b"$0\r\n\r\n"),
        (None, b"$-1\r\n"),
        (NullArray(), b"*-1\r\n"),
        ([], b"*0\r\n"),
        ([b"a", 1, [None]], b"*3\r\n$1\r\na\r\n:1\r\n*1\r\n$-1\r\n"),
    ],
)
def test_encode(reply: Reply, expected: bytes) -> None:
    assert encode(reply) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (b"0", 0),
        (b"-12", -12),
        (b"9223372036854775807", 2**63 - 1),
        (b"-9223372036854775808", -(2**63)),
        (b"9223372036854775808", None),
        (b"", None),
        (b"-0", None),
        (b"007", None),
        (b"+5", None),
        (b" 5", None),
        (b"5\n", None),
        (b"1_000", None),
        (b"1.5", None),
    ],
)
def test_parse_int64(raw: bytes, expected: int | None) -> None:
    assert parse_int64(raw) == expected
