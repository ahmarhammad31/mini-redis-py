# mini-redis-py

A Redis-compatible, in-memory key-value server written from scratch in Python 3.11+, using only the standard library.

**Status:** Phase 0 (project setup). Networking and commands are not implemented yet.

## Development setup (WSL / Linux)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

python -m miniredis --port 6380   # run
pytest                            # tests
ruff check . && ruff format --check .
mypy src
```
