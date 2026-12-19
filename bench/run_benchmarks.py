"""Benchmark both engines with redis-benchmark and write bench/results.md.

Run it from the repository root, inside the virtual environment, on an idle machine:

    python bench/run_benchmarks.py

If redis-server is installed, it is measured too, with persistence turned off.
"""

import csv
import platform
import random
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, MutableMapping
from datetime import date
from pathlib import Path
from statistics import median

from miniredis.hashtable import HashTable

PORT = 6399
ROUNDS = 5
REQUESTS = 100_000
CLIENTS = 50
PIPELINES = (1, 16)
TABLE_KEYS = 200_000


def server_commands(folder: str) -> dict[str, list[str]]:
    mini = [sys.executable, "-m", "miniredis", f"--port={PORT}", f"--snapshot={folder}/none"]
    commands = {
        "mini-redis-py (selectors)": [*mini, "--engine=selectors"],
        "mini-redis-py (asyncio)": [*mini, "--engine=asyncio"],
    }
    if path := shutil.which("redis-server"):
        commands["real Redis"] = [path, "--port", str(PORT), "--save", "", "--appendonly", "no"]
    return commands


def wait_until_ready(process: subprocess.Popen[bytes]) -> None:
    for _ in range(200):
        if process.poll() is not None:
            raise RuntimeError("server exited; is the port already in use?")
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=1).close()
            return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError("server did not start")


def redis_benchmark(pipeline: int) -> dict[str, tuple[float, float]]:
    """Return {"SET": (requests per second, p99 latency in ms), "GET": ...}."""
    command = ["redis-benchmark", "-p", str(PORT), "-t", "set,get", "--csv"]
    command += ["-n", str(REQUESTS), "-c", str(CLIENTS), "-P", str(pipeline)]
    result = subprocess.run(command, capture_output=True, text=True, check=True, timeout=300)
    lines = [line for line in result.stdout.splitlines() if line.startswith('"')]
    rows = list(csv.DictReader(lines))
    if {row["test"] for row in rows} != {"SET", "GET"}:
        raise RuntimeError(f"unexpected output: {result.stdout} {result.stderr}")
    return {row["test"]: (float(row["rps"]), float(row["p99_latency_ms"])) for row in rows}


def bench_servers() -> list[str]:
    lines = [
        "| Server | Pipeline | SET req/s | GET req/s | SET p99 (ms) | GET p99 (ms) |",
        "|---|---|---|---|---|---|",
    ]
    samples: dict[tuple[str, int], list[dict[str, tuple[float, float]]]] = {}
    with tempfile.TemporaryDirectory() as folder:
        commands = server_commands(folder)
        # Interleave the servers, so a slow spell on the machine affects all of them.
        for round_number in range(ROUNDS):
            for name, command in commands.items():
                process = subprocess.Popen(command, stdout=subprocess.DEVNULL)
                try:
                    wait_until_ready(process)
                    for pipeline in PIPELINES:
                        result = redis_benchmark(pipeline)
                        samples.setdefault((name, pipeline), []).append(result)
                        print(round_number + 1, name, pipeline, result, flush=True)
                finally:
                    process.terminate()
                    process.wait(timeout=10)
    for (name, pipeline), results in samples.items():
        rps = [f"{median(r[test][0] for r in results):,.0f}" for test in ("SET", "GET")]
        p99 = [f"{median(r[test][1] for r in results):.2f}" for test in ("SET", "GET")]
        lines.append(f"| {name} | {pipeline} | {' | '.join(rps + p99)} |")
    return lines


def time_table(make: Callable[[], MutableMapping[bytes, int]], keys: list[bytes]) -> list[float]:
    """Nanoseconds per operation for insert, lookup and delete."""
    lookups = random.Random(1).sample(keys, len(keys))
    table = make()
    times = [time.perf_counter()]
    for i, key in enumerate(keys):
        table[key] = i
    times.append(time.perf_counter())
    for key in lookups:
        table[key]
    times.append(time.perf_counter())
    for key in lookups:
        del table[key]
    times.append(time.perf_counter())
    return [(end - start) / len(keys) * 1e9 for start, end in zip(times, times[1:], strict=False)]


def bench_tables() -> list[str]:
    keys = [b"key:%d" % i for i in range(TABLE_KEYS)]
    medians = {}
    for name, make in {"HashTable": HashTable, "dict": dict}.items():
        runs = [time_table(make, keys) for _ in range(ROUNDS)]
        medians[name] = [median(column) for column in zip(*runs, strict=True)]
    lines = ["| Operation | HashTable (ns) | dict (ns) | dict is faster by |", "|---|---|---|---|"]
    rows = zip(("insert", "lookup", "delete"), medians["HashTable"], medians["dict"], strict=True)
    for operation, mine, builtin in rows:
        lines.append(f"| {operation} | {mine:,.0f} | {builtin:,.0f} | {mine / builtin:.1f}x |")
    return lines


def cpu_name() -> str:
    for line in Path("/proc/cpuinfo").read_text().splitlines():
        if line.startswith("model name"):
            return line.split(":", 1)[1].strip()
    return "unknown CPU"


def main() -> None:
    tables = bench_tables()
    servers = bench_servers()
    report = [
        "# Benchmark results",
        "",
        "Written by `bench/run_benchmarks.py`. Don't edit the numbers by hand.",
        "",
        f"- Date: {date.today()}",
        f"- Machine: {cpu_name()}, {platform.system()} {platform.release()}",
        f"- Python: {platform.python_version()}",
        "- The client and the server share one machine, so they compete for CPU time.",
        "",
        "## Server throughput",
        "",
        f"`redis-benchmark -t set,get -n {REQUESTS} -c {CLIENTS}`, median of {ROUNDS} runs.",
        "Pipeline 16 means the client sends 16 commands at a time without waiting.",
        "",
        *servers,
        "",
        "## Hash table against dict",
        "",
        f"{TABLE_KEYS:,} keys, time per operation, median of {ROUNDS} runs.",
        "",
        *tables,
        "",
    ]
    Path(__file__).with_name("results.md").write_text("\n".join(report))


if __name__ == "__main__":
    main()
