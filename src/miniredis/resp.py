"""RESP2, the Redis wire protocol: an incremental request parser and a reply encoder.

A client sends each command as an array of bulk strings. `SET name ali` is:

    *3\\r\\n  $3\\r\\nSET\\r\\n  $4\\r\\nname\\r\\n  $3\\r\\nali\\r\\n

The lengths come first, so values may contain any bytes, including \\r\\n.
Nothing in this module touches a socket, which makes it easy to test.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TypeAlias

CRLF = b"\r\n"
MAX_LINE = 64 * 1024
MAX_ARGS = 1024 * 1024
MAX_BULK = 512 * 1024 * 1024

INT64_MIN = -(2**63)
INT64_MAX = 2**63 - 1
_INTEGER = re.compile(rb"0|-?[1-9][0-9]{0,18}")


class ProtocolError(Exception):
    """The client sent bytes that are not valid RESP, so the connection can't continue."""


@dataclass(frozen=True, slots=True)
class SimpleString:
    value: str


@dataclass(frozen=True, slots=True)
class ErrorReply:
    message: str


@dataclass(frozen=True, slots=True)
class NullArray:
    """RESP2 has two nulls. `None` is the null bulk string; this is the null array."""


Reply: TypeAlias = "bytes | int | None | SimpleString | ErrorReply | NullArray | Sequence[Reply]"

OK = SimpleString("OK")


def parse_int64(raw: bytes) -> int | None:
    """Parse a signed 64-bit integer as strictly as Redis does, or return None.

    Plain int() is too generous: it accepts b" 5", b"+5" and b"1_000".
    """
    if _INTEGER.fullmatch(raw) is None:
        return None
    value = int(raw)
    return value if INT64_MIN <= value <= INT64_MAX else None


class RequestParser:
    """Turns a stream of arbitrary chunks into complete commands.

    TCP has no message boundaries: one recv() may hold half a command or twenty.
    Progress through a half-received command is kept between calls, so a large value
    arriving in many chunks isn't parsed again from the start each time.
    """

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._pos = 0  # everything before this index has been consumed
        self._args: list[bytes] = []
        self._missing = 0  # arguments still to read for the current command
        self._bulk_length: int | None = None  # set once a "$<length>" line has been read

    def feed(self, data: bytes) -> None:
        self._buffer += data

    def next_command(self) -> list[bytes] | None:
        """Return the next complete command, or None if more data is needed."""
        command = self._parse()
        if command is None:
            del self._buffer[: self._pos]
            self._pos = 0
        return command

    def _parse(self) -> list[bytes] | None:
        while self._missing == 0:
            line = self._read_line()
            if line is None:
                return None
            if not line.startswith(b"*"):
                # An "inline command": plain text, which lets you use the server from nc.
                words = line.split()
                if words:
                    return words
                continue
            count = parse_int64(line[1:])
            if count is None or count > MAX_ARGS:
                raise ProtocolError("invalid multibulk length")
            if count > 0:  # Redis ignores empty arrays
                self._missing = count
                self._args = []

        while self._missing > 0:
            if self._bulk_length is None:
                line = self._read_line()
                if line is None:
                    return None
                if not line.startswith(b"$"):
                    raise ProtocolError("expected '$'")
                length = parse_int64(line[1:])
                if length is None or not 0 <= length <= MAX_BULK:
                    raise ProtocolError("invalid bulk length")
                self._bulk_length = length

            end = self._pos + self._bulk_length
            if len(self._buffer) < end + len(CRLF):
                return None
            if self._buffer[end : end + len(CRLF)] != CRLF:
                raise ProtocolError("bulk string is not terminated by CRLF")
            self._args.append(bytes(self._buffer[self._pos : end]))
            self._pos = end + len(CRLF)
            self._bulk_length = None
            self._missing -= 1

        return self._args

    def _read_line(self) -> bytes | None:
        newline = self._buffer.find(b"\n", self._pos)
        line_end = len(self._buffer) if newline == -1 else newline
        if line_end - self._pos > MAX_LINE:
            raise ProtocolError("line is too long")
        if newline == -1:
            return None
        line = bytes(self._buffer[self._pos : newline])
        self._pos = newline + 1
        return line.removesuffix(b"\r")


def encode(reply: Reply) -> bytes:
    """Serialize a reply. The first byte tells the client which type follows."""
    if isinstance(reply, bytes):
        return b"$%d\r\n%b\r\n" % (len(reply), reply)
    if reply is None:
        return b"$-1\r\n"
    if isinstance(reply, int):
        return b":%d\r\n" % reply
    if isinstance(reply, SimpleString):
        return b"+%b\r\n" % reply.value.encode()
    if isinstance(reply, ErrorReply):
        # A newline here would end the reply early and corrupt the stream.
        message = reply.message.replace("\r", " ").replace("\n", " ")
        return b"-%b\r\n" % message.encode()
    if isinstance(reply, NullArray):
        return b"*-1\r\n"
    return b"*%d\r\n" % len(reply) + b"".join([encode(item) for item in reply])
