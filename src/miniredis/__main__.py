import argparse


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="miniredis",
        description="A Redis-compatible in-memory key-value server written in Python.",
    )
    parser.add_argument("--port", type=int, default=6380, help="TCP port to listen on")
    parser.add_argument("--host", default="127.0.0.1", help="interface to bind to")
    args = parser.parse_args(argv)
    print(f"mini-redis-py listening on {args.host}:{args.port} (not yet)")


if __name__ == "__main__":
    main()
