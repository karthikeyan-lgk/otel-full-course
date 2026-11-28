# Cascading failure, measured with OpenTelemetry

The lab behind **Cascading Failure Explained: The Day Microsoft 365 Fell Silent** on the Observability Labs channel.
Its own stack (Collector, Jaeger, Prometheus, Grafana) on the usual ports, so run it on its own.

**Lab simulation, not Microsoft's systems.** A small model of the chain in Microsoft's post-incident report for the
12 November 2026 outage (as summarised by
[365Fanatic](https://www.365fanatic.com/m365-outage-12-november-2026-final-report/)): a failover moves another team's
traffic onto a shared gateway pool, part of that pool is out for maintenance, and a connection-handling flaw makes
servers slow down when they are busiest.

- `gateway.py`: 7 replicas. Each connection setup takes one `asyncio.Lock`. The flaw: hold time grows once more
  than `DEFECT_THRESHOLD` (6) tasks are queued for the lock. Optional `SHED_WAITERS` answers 503 when that many are waiting.
- `client.py`: Poisson mail traffic (~110/s) plus chat traffic at the failover (`CHAT_RPS`, `FAILOVER_SHARE`), a
  balancer that probes every node each second (down after 2 failed checks, up after 2 good ones), 2 s timeouts,
  optional retries, `MAINT` nodes out of the pool, `FAILBACK_AT` to send the chat traffic back.
- Traces: `client.request` > `attempt` > `GET /connect` > `lock.wait`, `connection.setup`, `mailbox.open` (5% sampled).
- Metrics: `app.gateway.lock_wait` histogram per node, queued and in-flight gauges, user latency, requests by result,
  retries, shed, healthy nodes.

## Run it

Needs Docker with Compose and Python 3.10+.

```sh
cd labs/cascading-failure
docker compose -p cascade up -d --build      # 7 gateways, Collector, Jaeger :16686, Prometheus :9090, Grafana :3000
./run.sh S3_try MAINT=1 CHAT_RPS=80 FAILOVER_AT=60 DURATION=420
python3 analyze.py S3_try                    # warning vs users-felt-it, from Prometheus; writes out/summary.json
```

Grafana dashboard "Cascade" (anonymous admin), pick the run in `$scenario`. `batch.sh` and `batch2.sh` are every
recorded run (about 70 min each). Results from our runs are in `out/` (one line per second per run, node events,
`summary.json`).

## What we measured (failover at 60 s)

| Setup | Runs | Cascaded | Notes |
|---|---|---|---|
| 1 node in maintenance, no failover | 1 | 0 | 0 errors, worst p99 0.11 s |
| Failover, all 7 nodes | 1 | 0 | ~185 conn/s, 0 errors, worst p99 0.16 s |
| Failover + 1 node in maintenance | 5 | 4 | first node down 2:32 to 5:07 after the failover, all six within 14 to 24 s |
| same + 2 client retries | 3 | 2 | slowest users ~6 s instead of ~2 s |
| failover capped at half | 3 | 0 | one run lost a node briefly: 106 errors of 87k |
| refuse at 8 waiting for the lock | 3 | 0 | at most 26 refused of 106k |
| chat sent back at 300 s after a collapse | 1 | - | 0 successful requests for the next 3 minutes |

Warning = lock-wait p95 at least 2x its pre-failover median for 15 s. In the four collapses it fired 30 to 40 s after the
failover, 115 to 280 s before users' p99 passed 1 s. It also fired in the run that held, so it says spare capacity is
gone, not when a collapse will come. A gradual-rejoin run was left out: a client bug made it invalid.
