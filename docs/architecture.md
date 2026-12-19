# Architecture

## Reading order

Each file only needs the ones before it.

1. `examples/echo_server.py` and `create_listener` in `server.py`: basic sockets
2. `resp.py`: the protocol
3. `hashtable.py`: standalone, not used by the server
4. `expiry.py`, then `store.py`: the data
5. `commands.py`: what each command does
6. `session.py`: joins the parser to the commands
7. `server.py`, then `asyncio_server.py`: many clients at once
8. `persistence.py`: saving and loading
9. `__main__.py`: starts everything

## What happens to `SET name ali`

1. The selector reports that a client's socket is readable, and `_read` calls `recv`.
2. `Session.receive` gives the bytes to `RequestParser`. If the command is incomplete, the parser keeps what it has and nothing else happens until more bytes arrive.
3. `execute` looks up `SET` in the `COMMANDS` table, checks the number of arguments and calls `set_`.
4. `set_` changes the `Store` and returns `OK`.
5. `encode` turns that into `+OK\r\n`, which is added to the client's output buffer.
6. `_write` sends as much as the socket accepts. If some is left, the selector also watches for the socket to become writable.

## Design decisions

### Networking is separate from everything else
`Session` takes bytes and returns bytes. This lets two different servers share all the protocol and command code, and lets most tests run without a socket.

### One thread
Commands run one at a time, so `INCR` is atomic without any locks. Python threads wouldn't make the command work faster anyway, because the GIL lets only one thread run Python code at a time. The cost is that one slow command, such as `KEYS *` or `SAVE`, delays every client. Real Redis has the same trade-off for command execution.

### Parser state is kept between reads
The simple approach is to retry from the start of the command whenever more data arrives. For a command with many arguments arriving in many chunks, that repeats the same work again and again. The parser instead remembers which argument it is on.

### Slow clients can't use up all the memory
Once a client has 1 MB of unread replies, the server stops reading its requests until it catches up. This is called backpressure. asyncio gives the same protection through `await writer.drain()`.

### Expiry works in two ways
- **Lazy:** reading an expired key deletes it, so clients never see one.
- **Active:** every 100 ms the server deletes up to 1,000 expired keys, so keys that nobody reads don't stay in memory.

A min-heap finds the next key to expire without scanning everything. Changing a TTL leaves an old entry in the heap. Such entries are ignored when they come up, and the heap is rebuilt if they outnumber the real ones.

### Lists use `deque`
`LPUSH` and `LPOP` work at the front. That takes O(1) time for a `deque`, but O(n) for a Python `list`, which must shift every element. The cost is that `LRANGE` in the middle of a long list has to walk there.

### Snapshots
- **Not `pickle`,** because loading a pickle can run code hidden in the file.
- **Atomic:** data goes to a temporary file, then `fsync`, then `os.replace`. A crash leaves the old snapshot or the new one, never half of each.
- **Checked:** CRC32 detects accidental damage. It is not protection against someone changing the file on purpose, since they could recompute it.
- **Damaged files are renamed,** so the next `SAVE` can't overwrite data that might be recoverable. Real Redis refuses to start instead.

### `dict` instead of the custom hash table
Both have the same average complexity. `dict` is faster because it runs compiled C code and keeps its entries packed closely together in memory, while `HashTable` runs interpreted Python and follows several object references per lookup. The custom table also resizes all at once, which causes an occasional slow insert. Real Redis spreads that work over many operations.

## Differences from real Redis

- `TTL`, `KEYS` patterns and error messages follow Redis, but unknown-command errors don't list the arguments.
- `EXPIRE` doesn't support the `NX`, `XX`, `GT` and `LT` options, and `SET` doesn't support `GET`, `EXAT` and `PXAT`.
- There is no append-only file, replication, authentication, transactions or pub/sub.
