# mini-redis-py

A Redis-compatible, in-memory key-value server in Python 3.11+. It uses only the standard library, and the official `redis-cli`, `redis-benchmark` and the `redis` Python client can all talk to it.

```console
$ python -m miniredis
no snapshot at dump.mrdb, starting empty
mini-redis-py listening on 127.0.0.1:6380 (selectors)

$ redis-cli -p 6380
127.0.0.1:6380> SET name ali EX 100
OK
127.0.0.1:6380> TTL name
(integer) 100
127.0.0.1:6380> RPUSH list a b c
(integer) 3
127.0.0.1:6380> LRANGE list 0 -1
1) "a"
2) "b"
3) "c"
```

## Features

- **Two servers, one core:** an event loop built by hand on `selectors`, and an `asyncio` version to compare it with
- **RESP2 protocol parser** that handles partial reads and pipelining
- **Key expiry**, both when a key is read and in the background
- **Snapshots** in a custom binary format, with atomic writes and a CRC32 check
- **A hash table written from scratch**, benchmarked against `dict`

## Run it

On Linux or WSL:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python -m miniredis
```

Options: `--port` (6380), `--host` (127.0.0.1), `--snapshot` (dump.mrdb), `--engine` (`selectors` or `asyncio`).

There is no authentication or encryption, so keep it on `127.0.0.1`.

## Commands

| Group | Commands |
|---|---|
| Strings | `SET` (`NX`, `XX`, `EX`, `PX`, `KEEPTTL`), `GET`, `INCR`, `DECR`, `INCRBY`, `DECRBY` |
| Lists | `LPUSH`, `RPUSH`, `LPOP`, `RPOP`, `LRANGE`, `LLEN` |
| Keys | `DEL`, `EXISTS`, `TYPE`, `KEYS`, `DBSIZE`, `FLUSHALL` |
| Expiry | `EXPIRE`, `TTL`, `PTTL`, `PERSIST` |
| Server | `PING`, `ECHO`, `SAVE`, `QUIT`, `HELLO 2`, minimal `CONFIG GET` and `COMMAND` |

## How it works

```
 client bytes                                              reply bytes
      │                                                         ▲
      ▼                                                         │
┌───────────────────────────────────────────────────────────────┴──┐
│ server.py (selectors)   or   asyncio_server.py                   │  network I/O
└─────┬─────────────────────────────────────────────────────────▲──┘
      ▼                                                         │
   session.py ──► resp.py parser ──► commands.py ──► resp.py encoder
                                         │
                                         ▼
                        store.py ◄──► expiry.py (dict + heap)
                                         │
                                         ▼
                                 persistence.py (SAVE, load)
```

Only the top layer touches sockets. See [docs/architecture.md](docs/architecture.md) for the design decisions.

## Benchmarks

`redis-benchmark -t set,get -n 100000 -c 50` on an Intel i7-1185G7 under WSL 2 with Python 3.14.4. Each number is the median of 5 runs.

| Server | Pipeline | SET req/s | GET req/s |
|---|---|---|---|
| selectors | 1 | 18,342 | 21,542 |
| asyncio | 1 | 15,833 | 16,281 |
| selectors | 16 | 73,099 | 90,253 |
| asyncio | 16 | 69,735 | 85,616 |

The hand-written loop has higher throughput, but the asyncio version has lower p99 latency. Built-in `dict` is 5 to 16 times faster than the custom hash table, so the server uses `dict`. Full results are in [bench/results.md](bench/results.md). To reproduce them, run `python bench/run_benchmarks.py`, which also measures real Redis if `redis-server` is installed.

## Development

```bash
pytest --cov=miniredis
ruff check . && ruff format --check .
mypy src
```

## Limitations

- RESP2 only. Clients that ask for RESP3 are told to fall back.
- `SAVE` blocks every client while it writes, and data added after the last `SAVE` is lost when the server stops.
- One thread, so one CPU core.
