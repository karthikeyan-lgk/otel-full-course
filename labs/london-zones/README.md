# One zone loses power, two zones feel it: measured with OpenTelemetry

The lab behind **Disaster Recovery Explained: One Zone Lost Power, Two Zones Felt It** on the Observability Labs channel.
Its own stack (Collector, Jaeger, Prometheus, Grafana) on the usual ports, so run it on its own.

**Lab simulation, not Google's systems.** A small model of the shape of the Google Cloud europe-west2 (London) incident
of 20 October 2026, from Google's own incident reports
([incident Xs2XTHzAVC9YnafnPyzj](https://status.cloud.google.com/incidents/Xs2XTHzAVC9YnafnPyzj), reports of 22 Oct,
27 Oct and 4 Nov 2026; Google says a final report is still to come): a cable fault took out one utility feed, the
generator controller's undervoltage sensing was wired on the line side of the other feed's breaker so the generators
never started, the UPS ran down, and zone b went dark. Customers in zones a and c, which kept their power, also saw
impact; Google names control-plane dependencies across zonal boundaries.

- `zone.py`, one image in two roles, three zones each:
  - `app-a`, `app-b`, `app-c` (`ROLE=app`): what users call. `data` requests are served inside the zone; `control`
    requests need a lease from the control plane. `MODE=sync` looks the lease up on the leader in zone b,
    synchronously; `MODE=cached` reads the copy in its own zone.
  - `cplane-a`, `cplane-b`, `cplane-c` (`ROLE=cplane`): the control-plane stand-in. The leader is in zone b; the other
    copies refresh from it every 5 s and keep serving their last copy if it goes away.
  - `POST /power?on=0` is the facility losing power: the process then accepts connections and never answers.
- `client.py`, everything outside the zones:
  - users (60 requests/s, 30% of them control operations, a lab setting);
  - a balancer that health-checks each zone's app every second;
  - zone b's facility (feed A fails at `FAULT_AT`; with `PLC_FLAW=1` the sensor reads live voltage on the line side of
    the feed B breaker and the generator never starts; the UPS lasts `UPS_S` = 7 s, Google's 22:53 fault to its 23:00
    start);
  - our probes (a control operation on each zone every second, alert after 3 failures in a row);
  - a stand-in provider status page that posts `STATUS_DELAY` = 155 s after zone b goes dark. That delay is a SETTING
    copied from Google's timestamps (06:00 start, 08:35 first update, UTC), never a measurement.
- Time is compressed: 1 lab second stands for 1 real minute.
- Traces: `user.request` > `app.handle` > `cplane.lookup`, with `app.cplane.source_zone`, `app.cplane.target_zone`,
  `app.cplane.cross_zone` and `app.cplane.result`.
- Metrics: user requests by zone, kind and result; lookup count and duration by zone pair and result; balancer state,
  probe results, our alert, the status page, and zone b's facility (feed A, what the sensor reads, generator, power).

## Run it

Needs Docker with Compose and Python 3.10+.

```sh
cd labs/london-zones
docker compose -p london up -d --build       # 3 zones x (app + control plane), Collector, Jaeger :16686, Prometheus :9090, Grafana :3000
./run.sh sync_try MODE=sync PLC_FLAW=1       # 300 s; prints the events, then errors per zone per 15 s
./run.sh cached_try MODE=cached PLC_FLAW=1
```

Grafana dashboard "Lab: one zone loses power" (anonymous admin), pick the run in `$scenario`. `batch.sh` is every
recorded run (about 22 min). Results from our runs are in `out/` (one line per second per zone, plus the events) and
`recorded_runs.txt`.

## What we measured (fault at 60 s, errors counted after zone b is dark)

| Run | What | Zone a | Zone c |
|---|---|---|---|
| `normal` | no fault | 0 of 4,409 | 0 of 4,397 |
| `plc_ok` | feed A lost, sensor wired right: generator started at 61 s | 0 of 4,465 | 0 of 4,397 |
| `sync` | feed A lost, sensor on the line side, synchronous lease lookups in zone b | 1,912 of 6,503 (29.4%) | 1,916 of 6,429 (29.8%) |
| `cached` | same failure, each zone reads its own copy | 0 of 6,376 | 0 of 6,538 |

- In `sync`, every failure was a control operation and every data read worked: 30% is the control share we set, so
  every operation that needed a lease from zone b failed and nothing else did. Zones a and c passed their health checks
  the whole time.
- Every `cplane.lookup` timeout was a to b or c to b; none stayed inside a zone.
- In `cached`, the only failures (43) were zone b's own requests in flight when it went dark.
- Our probe alerted for zones a and c 6.1 lab minutes after the blackout (zone b 9.1, because each probe to a dark
  zone waits out its 3 s timeout). The status page posted at 155, as set.
- The cost of the fix: a zone's copy can be up to 5 lab seconds old, so it suits config and leases that change slowly.
