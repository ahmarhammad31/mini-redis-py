# Benchmark results

Written by `bench/run_benchmarks.py`. Don't edit the numbers by hand.

- Date: 2026-12-19
- Machine: 11th Gen Intel(R) Core(TM) i7-1185G7 @ 3.00GHz, Linux 6.18.58.1-microsoft-standard-WSL2
- Python: 3.14.4
- The client and the server share one machine, so they compete for CPU time.

## Server throughput

`redis-benchmark -t set,get -n 100000 -c 50`, median of 5 runs.
Pipeline 16 means the client sends 16 commands at a time without waiting.

| Server | Pipeline | SET req/s | GET req/s | SET p99 (ms) | GET p99 (ms) |
|---|---|---|---|---|---|
| mini-redis-py (selectors) | 1 | 18,342 | 21,542 | 6.15 | 5.22 |
| mini-redis-py (selectors) | 16 | 73,099 | 90,253 | 20.78 | 17.04 |
| mini-redis-py (asyncio) | 1 | 15,833 | 16,281 | 5.10 | 4.82 |
| mini-redis-py (asyncio) | 16 | 69,735 | 85,616 | 18.19 | 13.73 |

## Hash table against dict

200,000 keys, time per operation, median of 5 runs.

| Operation | HashTable (ns) | dict (ns) | dict is faster by |
|---|---|---|---|
| insert | 2,461 | 156 | 15.8x |
| lookup | 1,389 | 264 | 5.3x |
| delete | 1,929 | 303 | 6.4x |
