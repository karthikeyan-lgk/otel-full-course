"""Mail users + the load balancer in front of the gateway pool, plus the failover switch.

Mail clients send MAIL_RPS connections/s (Poisson). At FAILOVER_AT seconds another region's chat traffic
(CHAT_RPS x FAILOVER_SHARE) is moved onto this same pool. MAINT nodes are out for maintenance (never used).
The balancer probes every node each second (1 s timeout); 2 failed probes mark it down, 2 good ones bring it back
(with RAMP_S > 0 a returning node is admitted only a growing share of what it is sent, the rest is refused at
the balancer, so it is not flattened the moment it comes back). A user request times out after TIMEOUT s and is
retried up to RETRIES times, at once (BACKOFF=0) or with jittered exponential backoff (BACKOFF base seconds).

Writes out/<SCENARIO>.jsonl (one line per second) and out/<SCENARIO>_events.json (node down/up times).
"""
import asyncio, json, os, random, socket, time
from pathlib import Path
import aiohttp
from opentelemetry import propagate
from opentelemetry.metrics import Observation
from opentelemetry.trace import SpanKind, Status, StatusCode
from otel_setup import setup, node_name, BUCKETS

E = os.environ.get
SCEN = E("SCENARIO", "manual")
DURATION, FAILOVER_AT = float(E("DURATION", "360")), float(E("FAILOVER_AT", "120"))
MAIL_RPS, CHAT_RPS, SHARE = float(E("MAIL_RPS", "120")), float(E("CHAT_RPS", "90")), float(E("FAILOVER_SHARE", "1"))
MAINT, RETRIES, BACKOFF = int(E("MAINT", "1")), int(E("RETRIES", "0")), float(E("BACKOFF", "0"))
TIMEOUT, RAMP_S = float(E("TIMEOUT", "2")), float(E("RAMP_S", "0"))
FAILBACK_AT = float(E("FAILBACK_AT", "-1"))  # chat traffic leaves the pool again (>= 0 to enable)
tracer, meter, tp, mp = setup("mail-clients", sample=float(E("TRACE_SAMPLE", "0.05")))
A = {"app.scenario": SCEN}
OUT = Path("/app/out"); OUT.mkdir(exist_ok=True)

nodes = sorted({ai[4][0] for ai in socket.getaddrinfo("gateway", 8080, proto=socket.IPPROTO_TCP)})
maint, active = nodes[:MAINT], nodes[MAINT:]
NAME = {n: node_name(n) for n in nodes}
H = {n: {"up": True, "ok": 0, "fail": 0, "since": -1e9} for n in active}  # nodes start fully weighted
T0 = time.monotonic()
now = lambda: time.monotonic() - T0
events, sec = [], {}

latency = meter.create_histogram("app.user.latency", unit="s", description="what the user waited, retries included",
                                 explicit_bucket_boundaries_advisory=BUCKETS)
results = meter.create_counter("app.user.requests", description="user requests by result")
retries = meter.create_counter("app.user.retries", description="extra attempts sent by clients")
meter.create_observable_gauge("app.lb.healthy_nodes", [lambda o: [Observation(sum(h["up"] for h in H.values()), A)]])
meter.create_observable_gauge("app.lb.pool_nodes", [lambda o: [Observation(len(nodes), A)]])
meter.create_observable_gauge("app.failover.active", [lambda o: [Observation(int(0 <= FAILOVER_AT <= now() and not (0 <= FAILBACK_AT <= now())), A)]])


def bucket():
    s = int(now())
    return sec.setdefault(s, {"t": s, "sent": 0, "ok": 0, "err": 0, "retries": 0, "lat": []})


def weight(n):
    h = H[n]
    if not h["up"]:
        return 0.0
    return 1.0 if RAMP_S <= 0 else max(0.05, min(1.0, (now() - h["since"]) / RAMP_S))


async def probe_loop(session):
    async def probe(n):
        try:
            async with session.get(f"http://{n}:8080/health", timeout=aiohttp.ClientTimeout(total=1)) as r:
                good = r.status == 200
        except Exception:
            good = False
        h = H[n]
        h["ok"], h["fail"] = (h["ok"] + 1, 0) if good else (0, h["fail"] + 1)
        if h["up"] and h["fail"] >= 2:
            h["up"] = False; events.append({"t": round(now(), 1), "node": NAME[n], "event": "down"})
        elif not h["up"] and h["ok"] >= 2:
            h["up"], h["since"] = True, now(); events.append({"t": round(now(), 1), "node": NAME[n], "event": "up"})
    while now() < DURATION:
        await asyncio.gather(*(probe(n) for n in active))
        await asyncio.sleep(1)


async def user_request(session, kind):
    t0, b = time.perf_counter(), bucket()
    b["sent"] += 1
    with tracer.start_as_current_span("client.request", kind=SpanKind.CLIENT,
                                      attributes={"app.client.kind": kind, "app.scenario": SCEN}) as span:
        ok = False
        for attempt in range(RETRIES + 1):
            if attempt:
                retries.add(1, {**A, "app.client.kind": kind}); bucket()["retries"] += 1
                if BACKOFF:
                    await asyncio.sleep(BACKOFF * 2 ** (attempt - 1) * random.uniform(0.5, 1.5))
            up = [n for n in active if weight(n) > 0]
            if not up:
                span.set_attribute("app.error", "no healthy node"); continue
            n = random.choices(up, [weight(x) for x in up])[0]
            if RAMP_S > 0 and random.random() > weight(n):
                span.set_attribute("app.error", "throttled during rejoin"); continue
            with tracer.start_as_current_span("attempt", attributes={"app.attempt": attempt, "server.address": NAME[n]}) as a:
                hdr = {}; propagate.inject(hdr)
                try:
                    async with session.get(f"http://{n}:8080/connect?kind={kind}", headers=hdr,
                                           timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as r:
                        ok = r.status == 200
                        if not ok: a.set_status(Status(StatusCode.ERROR, f"http {r.status}"))
                except asyncio.TimeoutError:
                    a.set_status(Status(StatusCode.ERROR, "timeout"))
                except Exception as e:
                    a.set_status(Status(StatusCode.ERROR, type(e).__name__))
            if ok:
                break
        dt = time.perf_counter() - t0
        span.set_attribute("app.attempts", attempt + 1)
        if not ok: span.set_status(Status(StatusCode.ERROR, "user saw an error"))
    latency.record(dt, {**A, "app.client.kind": kind})
    results.add(1, {**A, "app.client.kind": kind, "app.result": "ok" if ok else "error"})
    e = bucket(); e["ok" if ok else "err"] += 1; e["lat"].append(dt)


async def arrivals(session, kind, rate_at):
    tasks = set()
    while now() < DURATION:
        r = rate_at(now())
        if r <= 0:
            await asyncio.sleep(0.2); continue
        await asyncio.sleep(random.expovariate(r))
        t = asyncio.create_task(user_request(session, kind)); tasks.add(t); t.add_done_callback(tasks.discard)
    await asyncio.gather(*tasks, return_exceptions=True)


async def main():
    print(f"[{SCEN}] pool {len(nodes)} nodes, maintenance {len(maint)}, active {len(active)}", flush=True)
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as s:
        chat = lambda t: CHAT_RPS * SHARE if 0 <= FAILOVER_AT <= t and not (0 <= FAILBACK_AT <= t) else 0
        await asyncio.gather(probe_loop(s), arrivals(s, "mail", lambda t: MAIL_RPS), arrivals(s, "chat", chat))
    with open(OUT / f"{SCEN}.jsonl", "w") as f:
        for k in sorted(sec):
            b = sec[k]; lat = sorted(b.pop("lat"))
            b["p99"] = round(lat[int(0.99 * (len(lat) - 1))], 3) if lat else None
            f.write(json.dumps(b) + "\n")
    (OUT / f"{SCEN}_events.json").write_text(json.dumps({"maintenance": [NAME[n] for n in maint], "active": [NAME[n] for n in active], "events": events}, indent=1))
    tp.force_flush(); mp.force_flush()
    print(f"[{SCEN}] done, {len(events)} health events", flush=True)

asyncio.run(main())
