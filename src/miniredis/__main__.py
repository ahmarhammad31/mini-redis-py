"""Command-line entry point: python -m miniredis"""

import argparse
import signal
import sys
from pathlib import Path

from miniredis.asyncio_server import AsyncioServer
from miniredis.commands import Context
from miniredis.persistence import load_or_quarantine
from miniredis.server import SelectorServer, create_listener
from miniredis.store import Store

ENGINES: dict[str, type[SelectorServer] | type[AsyncioServer]] = {
    "selectors": SelectorServer,
    "asyncio": AsyncioServer,
}


def port_number(text: str) -> int:
    port = int(text)  # argparse turns a ValueError into a usage message
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 0 and 65535")
    return port


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="miniredis",
        description="A Redis-compatible in-memory key-value server written in Python.",
    )
    parser.add_argument("--port", type=port_number, default=6380, help="TCP port to listen on")
    parser.add_argument("--host", default="127.0.0.1", help="interface to bind to")
    parser.add_argument(
        "--snapshot", type=Path, default=Path("dump.mrdb"), help="file used by SAVE and at startup"
    )
    parser.add_argument(
        "--engine", choices=sorted(ENGINES), default="selectors", help="event loop to use"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    store = Store()
    try:
        listener = create_listener(args.host, args.port)
        print(load_or_quarantine(store, args.snapshot), flush=True)
    except OSError as error:
        sys.exit(f"miniredis: cannot start: {error}")

    server = ENGINES[args.engine](listener, Context(store, args.snapshot))
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: server.stop())

    host, port = listener.getsockname()
    print(f"mini-redis-py listening on {host}:{port} ({args.engine})", flush=True)
    server.run()
    print("stopped", flush=True)


if __name__ == "__main__":
    main()
