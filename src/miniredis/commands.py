"""The commands clients can run, and the table that maps names to functions."""

import re
import sys
import traceback
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import NoReturn

from miniredis import __version__, persistence
from miniredis.resp import (
    INT64_MAX,
    INT64_MIN,
    OK,
    ErrorReply,
    NullArray,
    Reply,
    SimpleString,
    parse_int64,
)
from miniredis.store import Store, WrongTypeError

NOT_AN_INTEGER = "ERR value is not an integer or out of range"
SYNTAX_ERROR = "ERR syntax error"
WRONG_TYPE = "WRONGTYPE Operation against a key holding the wrong kind of value"


class CommandError(Exception):
    """Carries an error message back to the client."""


@dataclass(frozen=True, slots=True)
class Context:
    """What a command can act on."""

    store: Store
    snapshot_path: Path


Args = Sequence[bytes]  # the arguments, without the command name
Handler = Callable[[Context, Args], Reply]


@dataclass(frozen=True, slots=True)
class Command:
    handler: Handler
    min_args: int
    max_args: int | None  # None means no limit


def execute(ctx: Context, request: Sequence[bytes]) -> Reply:
    """Run one command. Every failure becomes an error reply; nothing is raised."""
    name, args = request[0], request[1:]
    command = COMMANDS.get(name.upper())
    if command is None:
        return ErrorReply(f"ERR unknown command '{_printable(name)}'")
    too_many = command.max_args is not None and len(args) > command.max_args
    if len(args) < command.min_args or too_many:
        lowered = _printable(name.lower())
        return ErrorReply(f"ERR wrong number of arguments for '{lowered}' command")
    try:
        return command.handler(ctx, args)
    except CommandError as error:
        return ErrorReply(str(error))
    except WrongTypeError:
        return ErrorReply(WRONG_TYPE)
    except Exception:
        # A bug in one command must not take the server down for everyone else.
        traceback.print_exc(file=sys.stderr)
        return ErrorReply("ERR internal error")


def _printable(raw: bytes) -> str:
    return raw[:128].decode("utf-8", "backslashreplace")


def _integer(raw: bytes) -> int:
    value = parse_int64(raw)
    if value is None:
        raise CommandError(NOT_AN_INTEGER)
    return value


# --- Connection and server ---------------------------------------------------


def ping(ctx: Context, args: Args) -> Reply:
    return args[0] if args else SimpleString("PONG")


def echo(ctx: Context, args: Args) -> Reply:
    return args[0]


def quit_(ctx: Context, args: Args) -> Reply:
    return OK  # Session closes the connection after sending this


def hello(ctx: Context, args: Args) -> Reply:
    """Client libraries use this to negotiate the protocol version. We speak only 2."""
    if args and args[0] != b"2":
        raise CommandError("NOPROTO unsupported protocol version")
    if len(args) > 1:
        raise CommandError(SYNTAX_ERROR)
    return [b"server", b"mini-redis-py", b"version", __version__.encode(), b"proto", 2]


def command_info(ctx: Context, args: Args) -> Reply:
    return []  # redis-cli asks for this at startup; an empty list just disables its hints


def config(ctx: Context, args: Args) -> Reply:
    """CONFIG GET, which redis-benchmark calls before it starts."""
    if args[0].upper() != b"GET":
        raise CommandError("ERR only CONFIG GET is supported")
    settings = {b"save": b"", b"appendonly": b"no"}
    reply: list[bytes] = []
    for name in args[1:]:
        if name.lower() in settings:
            reply += [name.lower(), settings[name.lower()]]
    return reply


def save(ctx: Context, args: Args) -> Reply:
    try:
        persistence.save(ctx.store, ctx.snapshot_path)
    except OSError as error:
        raise CommandError(f"ERR could not save: {error.strerror}") from error
    return OK


# --- Keys --------------------------------------------------------------------


def delete(ctx: Context, args: Args) -> Reply:
    # get() first, so that a key which has already expired isn't counted as deleted.
    return sum(ctx.store.get(key) is not None and ctx.store.delete(key) for key in args)


def exists(ctx: Context, args: Args) -> Reply:
    return sum(ctx.store.get(key) is not None for key in args)


def type_(ctx: Context, args: Args) -> Reply:
    value = ctx.store.get(args[0])
    if value is None:
        return SimpleString("none")
    return SimpleString("list" if isinstance(value, deque) else "string")


def keys(ctx: Context, args: Args) -> Reply:
    matches = glob_to_regex(args[0]).fullmatch
    return [key for key, _, _ in ctx.store.items() if matches(key)]


def dbsize(ctx: Context, args: Args) -> Reply:
    return len(ctx.store)


def flushall(ctx: Context, args: Args) -> Reply:
    if args and args[0].upper() not in (b"SYNC", b"ASYNC"):
        raise CommandError(SYNTAX_ERROR)
    ctx.store.clear()
    return OK


def glob_to_regex(pattern: bytes) -> re.Pattern[bytes]:
    """Translate a Redis pattern: * ? [abc] [a-z] [^abc] and backslash escapes."""
    out = bytearray()
    i = 0
    while i < len(pattern):
        char = pattern[i : i + 1]
        i += 1
        if char == b"*":
            if not out.endswith(b".*"):  # "**" means the same as "*" but is slow in re
                out += b".*"
        elif char == b"?":
            out += b"."
        elif char == b"[" and (closing := pattern.find(b"]", i)) != -1:
            members = pattern[i:closing]
            negated = members.startswith(b"^")
            # Escape everything except "-", which keeps its meaning as a range.
            escaped = re.escape(members.removeprefix(b"^")).replace(b"\\-", b"-")
            if escaped:
                out += b"[" + (b"^" if negated else b"") + escaped + b"]"
            else:
                out += b"." if negated else b"(?!)"  # any byte, or no byte at all
            i = closing + 1
        else:
            if char == b"\\" and i < len(pattern):
                char = pattern[i : i + 1]
                i += 1
            out += re.escape(char)
    try:
        return re.compile(bytes(out), re.DOTALL)
    except re.error as error:  # for example the backwards range [z-a]
        raise CommandError("ERR invalid pattern") from error


# --- Strings -----------------------------------------------------------------


def get(ctx: Context, args: Args) -> Reply:
    return ctx.store.get_string(args[0])


def set_(ctx: Context, args: Args) -> Reply:
    """SET key value [NX | XX] [EX seconds | PX milliseconds | KEEPTTL]"""
    key, value = args[0], args[1]
    condition: bytes | None = None
    deadline: int | None = None
    keep_ttl = False

    options = iter(args[2:])
    for raw in options:
        option = raw.upper()
        if option in (b"NX", b"XX") and condition in (None, option):
            condition = option
        elif option == b"KEEPTTL" and deadline is None:
            keep_ttl = True
        elif option in (b"EX", b"PX") and deadline is None and not keep_ttl:
            amount = next(options, None)
            if amount is None:
                raise CommandError(SYNTAX_ERROR)
            duration = _integer(amount)
            if duration <= 0:
                _invalid_expire("set")
            deadline = _deadline(ctx, duration * 1000 if option == b"EX" else duration, "set")
        else:
            raise CommandError(SYNTAX_ERROR)

    if condition is not None:
        key_exists = ctx.store.get(key) is not None
        if key_exists != (condition == b"XX"):
            return None
    elif keep_ttl:
        ctx.store.get(key)  # drops an expired key, so its old deadline isn't kept

    ctx.store.set(key, value)
    if deadline is not None:
        ctx.store.set_deadline(key, deadline)
    elif not keep_ttl:
        ctx.store.clear_deadline(key)
    return OK


def _add(ctx: Context, key: bytes, amount: int) -> Reply:
    current = ctx.store.get_string(key)
    total = (0 if current is None else _integer(current)) + amount
    if not INT64_MIN <= total <= INT64_MAX:
        raise CommandError("ERR increment or decrement would overflow")
    ctx.store.set(key, b"%d" % total)
    return total


def incr(ctx: Context, args: Args) -> Reply:
    return _add(ctx, args[0], 1)


def decr(ctx: Context, args: Args) -> Reply:
    return _add(ctx, args[0], -1)


def incrby(ctx: Context, args: Args) -> Reply:
    return _add(ctx, args[0], _integer(args[1]))


def decrby(ctx: Context, args: Args) -> Reply:
    return _add(ctx, args[0], -_integer(args[1]))


# --- Expiry ------------------------------------------------------------------


def _invalid_expire(command: str) -> NoReturn:
    raise CommandError(f"ERR invalid expire time in '{command}' command")


def _deadline(ctx: Context, duration_ms: int, command: str) -> int:
    deadline = ctx.store.now() + duration_ms
    if not INT64_MIN <= deadline <= INT64_MAX:  # it has to fit in the snapshot format
        _invalid_expire(command)
    return deadline


def expire(ctx: Context, args: Args) -> Reply:
    key = args[0]
    seconds = _integer(args[1])
    deadline = _deadline(ctx, seconds * 1000, "expire")
    if ctx.store.get(key) is None:
        return 0
    if seconds <= 0:
        ctx.store.delete(key)
    else:
        ctx.store.set_deadline(key, deadline)
    return 1


def pttl(ctx: Context, args: Args) -> Reply:
    return _remaining_ms(ctx, args[0])


def ttl(ctx: Context, args: Args) -> Reply:
    remaining = _remaining_ms(ctx, args[0])
    return remaining if remaining < 0 else (remaining + 500) // 1000  # rounds like Redis


def _remaining_ms(ctx: Context, key: bytes) -> int:
    """Milliseconds left, -1 if the key never expires, or -2 if there is no such key."""
    if ctx.store.get(key) is None:
        return -2
    deadline = ctx.store.get_deadline(key)
    return -1 if deadline is None else max(0, deadline - ctx.store.now())


def persist(ctx: Context, args: Args) -> Reply:
    return int(ctx.store.get(args[0]) is not None and ctx.store.clear_deadline(args[0]))


# --- Lists -------------------------------------------------------------------
# A deque adds and removes at both ends in O(1). A Python list would have to shift
# every element on LPUSH and LPOP, which is O(n).


def _list_for_push(ctx: Context, key: bytes) -> deque[bytes]:
    items = ctx.store.get_list(key)
    if items is None:
        items = deque()
        ctx.store.set(key, items)
    return items


def lpush(ctx: Context, args: Args) -> Reply:
    items = _list_for_push(ctx, args[0])
    items.extendleft(args[1:])
    return len(items)


def rpush(ctx: Context, args: Args) -> Reply:
    items = _list_for_push(ctx, args[0])
    items.extend(args[1:])
    return len(items)


def lpop(ctx: Context, args: Args) -> Reply:
    return _pop(ctx, args, deque.popleft)


def rpop(ctx: Context, args: Args) -> Reply:
    return _pop(ctx, args, deque.pop)


def _pop(ctx: Context, args: Args, take: Callable[[deque[bytes]], bytes]) -> Reply:
    key = args[0]
    count: int | None = None
    if len(args) == 2:
        count = parse_int64(args[1])
        if count is None or count < 0:
            raise CommandError("ERR value is out of range, must be positive")

    items = ctx.store.get_list(key)
    if items is None:
        return None if count is None else NullArray()
    if count is None:
        reply: Reply = take(items)
    else:
        reply = [take(items) for _ in range(min(count, len(items)))]
    if not items:
        ctx.store.delete(key)  # Redis never keeps an empty list
    return reply


def lrange(ctx: Context, args: Args) -> Reply:
    start, stop = _integer(args[1]), _integer(args[2])
    items = ctx.store.get_list(args[0])
    if items is None:
        return []
    if start < 0:
        start = max(0, start + len(items))
    if stop < 0:
        stop += len(items)
    end = min(stop + 1, len(items))  # unlike a Python slice, `stop` is included
    return list(islice(items, start, end)) if start < end else []


def llen(ctx: Context, args: Args) -> Reply:
    items = ctx.store.get_list(args[0])
    return 0 if items is None else len(items)


COMMANDS: dict[bytes, Command] = {
    b"PING": Command(ping, 0, 1),
    b"ECHO": Command(echo, 1, 1),
    b"QUIT": Command(quit_, 0, None),
    b"HELLO": Command(hello, 0, None),
    b"COMMAND": Command(command_info, 0, None),
    b"CONFIG": Command(config, 2, None),
    b"SAVE": Command(save, 0, 0),
    b"DEL": Command(delete, 1, None),
    b"EXISTS": Command(exists, 1, None),
    b"TYPE": Command(type_, 1, 1),
    b"KEYS": Command(keys, 1, 1),
    b"DBSIZE": Command(dbsize, 0, 0),
    b"FLUSHALL": Command(flushall, 0, 1),
    b"GET": Command(get, 1, 1),
    b"SET": Command(set_, 2, None),
    b"INCR": Command(incr, 1, 1),
    b"DECR": Command(decr, 1, 1),
    b"INCRBY": Command(incrby, 2, 2),
    b"DECRBY": Command(decrby, 2, 2),
    b"EXPIRE": Command(expire, 2, 2),
    b"TTL": Command(ttl, 1, 1),
    b"PTTL": Command(pttl, 1, 1),
    b"PERSIST": Command(persist, 1, 1),
    b"LPUSH": Command(lpush, 2, None),
    b"RPUSH": Command(rpush, 2, None),
    b"LPOP": Command(lpop, 1, 2),
    b"RPOP": Command(rpop, 1, 2),
    b"LRANGE": Command(lrange, 3, 3),
    b"LLEN": Command(llen, 1, 1),
}
