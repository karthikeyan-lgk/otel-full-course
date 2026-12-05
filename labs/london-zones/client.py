"""Users, the load balancer, zone B's facility, our outside probes, and a stand-in provider status page.

Lab stand-in, not Google's systems. Time is compressed: 1 lab second stands for 1 real minute.
- Users send USER_RPS requests/s (Poisson). The balancer health-checks each zone's app every second (0.5 s timeout;
  2 misses = out, 2 good = back) and spreads requests over the zones it thinks are up. No retries.
- Facility, zone B (FAULT_AT >= 0): utility feed A fails. The PLC's undervoltage input is wired on the line side of
  the isolated feed B breaker (PLC_FLAW=1), so it reads live voltage and never starts the generator. The UPS carries the
  load for UPS_S seconds (lab setting: Google's report gives 22:53 for the feed fault and 23:00 for the start, so 7),
  then zone B's app and control plane go dark. With PLC_FLAW=0 the generator starts after GEN_START s and nothing drops.
- Requests: CONTROL_SHARE of them (lab setting, 0.3) are control operations that need a lease from the control
  plane; the rest are data reads served inside the zone.
- Our probes: a control operation on each zone's app, from outside, every PROBE_S s (3 s timeout). An alert fires for a zone after
  ALERT_AFTER failures in a row.
- Provider status page: posts STATUS_DELAY s after zone B goes dark. A lab SETTING copied from Google's own
  timestamps (06:00 start, 08:35 first update = 155 min), never a measurement.
Writes out/<SCENARIO>.jsonl (one line per second, per zone) and out/<SCENARIO>_events.json.
"""
import asyncio, json, os, random, time
from pathlib import Path
import aiohttp
from opentelemetry import propagate
from opentelemetry.metrics import Observation
from opentelemetry.trace import SpanKind, Status, StatusCode
from otel_setup import setup, BUCKETS

E = os.environ.get
SCEN = E("SCENARIO", "manual")
DURATION, USER_RPS = float(E("DURATION", "300")), float(E("USER_RPS", "60"))
FAULT_AT, PLC_FLAW = float(E("FAULT_AT", "60")), E("PLC_FLAW", "1") == "1"
UPS_S, GEN_START = float(E("UPS_S", "7")), float(E("GEN_START", "1"))
PROBE_S, ALERT_AFTER, STATUS_DELAY = float(E("PROBE_S", "1")), int(E("ALERT_AFTER", "3")), float(E("STATUS_DELAY", "155"))
USER_TIMEOUT = float(E("USER_TIMEOUT", "3"))
CONTROL_SHARE = float(E("CONTROL_SHARE", "0.3"))  # lab setting: share of user requests that need the control plane
ZONES = ["a", "b", "c"]
tracer, meter, tp, mp = setup("users", sample=float(E("TRACE_SAMPLE", "0.1")))
A = {"app.scenario": SCEN}
OUT = Path("/app/out"); OUT.mkdir(exist_ok=True)
T0 = time.monotonic()
now = lambda: time.monotonic() - T0
events, sec = [], {}
LB = {z: {"up": True, "ok": 0, "fail": 0} for z in ZONES}
PROBE = {z: {"streak": 0, "alert": False, "last": 1} for z in ZONES}
FAC = {"feed_a": 1, "feed_b_sensed": 1, "generator": 0, "ups_s": UPS_S, "zone_b_power": 1}
STATUS = {"posted": 0}


def event(name, **kw):
    e = {"t": round(now(), 1), "event": name, **kw}
    events.append(e)
    print(f"[{SCEN}] {e}", flush=True)


latency = meter.create_histogram("app.user.latency", unit="s", description="what the user waited",
                                 explicit_bucket_boundaries_advisory=BUCKETS)
results = meter.create_counter("app.user.requests", description="user requests by the zone that served them and result")
meter.create_observable_gauge("lab.lb.zone_up", [lambda o: [Observation(int(LB[z]["up"]), {**A, "app.zone": z}) for z in ZONES]])
meter.create_observable_gauge("lab.probe.ok", [lambda o: [Observation(PROBE[z]["last"], {**A, "app.zone": z}) for z in ZONES]])
meter.create_observable_gauge("lab.alert.firing", [lambda o: [Observation(int(PROBE[z]["alert"]), {**A, "app.zone": z}) for z in ZONES]])
meter.create_observable_gauge("lab.status_page.posted", [lambda o: [Observation(STATUS["posted"], A)]])
meter.create_observable_gauge("lab.facility.state", [lambda o: [Observation(v, {**A, "app.zone": "b", "lab.facility.part": k})
                                                               for k, v in FAC.items()]])


def bucket(z):
    s = int(now())
    row = sec.setdefault(s, {"t": s})
    return row.setdefault(z, {"sent": 0, "ok": 0, "err": 0, "lat": []})


async def lb_health(session):
    async def check(z):
        try:
            async with session.get(f"http://app-{z}:8080/health", timeout=aiohttp.ClientTimeout(total=0.5)) as r:
                good = r.status == 200
        except Exception:
            good = False
        h = LB[z]
        h["ok"], h["fail"] = (h["ok"] + 1, 0) if good else (0, h["fail"] + 1)
        if h["up"] and h["fail"] >= 2:
            h["up"] = False; event("lb_zone_out", zone=z)
        elif not h["up"] and h["ok"] >= 2:
            h["up"] = True; event("lb_zone_back", zone=z)
    while now() < DURATION:
        await asyncio.gather(*(check(z) for z in ZONES))
        await asyncio.sleep(1)


async def user_request(session):
    up = [z for z in ZONES if LB[z]["up"]] or ZONES
    z = random.choice(up)
    kind = "control" if random.random() < CONTROL_SHARE else "data"
    b = bucket(z); b["sent"] += 1
    t0 = time.perf_counter()
    with tracer.start_as_current_span("user.request", kind=SpanKind.CLIENT, attributes={**A, "app.zone": z, "app.request.kind": kind}) as span:
        headers = {}
        propagate.inject(headers)
        try:
            async with session.get(f"http://app-{z}:8080/req?kind={kind}", headers=headers,
                                   timeout=aiohttp.ClientTimeout(total=USER_TIMEOUT)) as r:
                ok = r.status == 200
                await r.read()
        except Exception:
            ok = False
        if not ok:
            span.set_status(Status(StatusCode.ERROR))
    dt = time.perf_counter() - t0
    b["ok" if ok else "err"] += 1; b["lat"].append(dt)
    if not ok and kind == "control": b["err_control"] = b.get("err_control", 0) + 1
    results.add(1, {**A, "app.zone": z, "app.request.kind": kind, "app.result": "ok" if ok else "error"})
    latency.record(dt, {**A, "app.zone": z})


async def users(session):
    tasks = set()
    while now() < DURATION:
        t = asyncio.create_task(user_request(session)); tasks.add(t); t.add_done_callback(tasks.discard)
        await asyncio.sleep(random.expovariate(USER_RPS))
    await asyncio.gather(*tasks, return_exceptions=True)


async def probes(session):
    async def probe(z):
        try:
            async with session.get(f"http://app-{z}:8080/req?kind=control", timeout=aiohttp.ClientTimeout(total=3)) as r:
                good = r.status == 200
        except Exception:
            good = False
        p = PROBE[z]; p["last"] = int(good)
        p["streak"] = 0 if good else p["streak"] + 1
        if not p["alert"] and p["streak"] >= ALERT_AFTER:
            p["alert"] = True; event("our_alert", zone=z)
        elif p["alert"] and good:
            p["alert"] = False; event("our_alert_cleared", zone=z)
    async def loop(z):  # one loop per zone, so a hanging zone doesn't slow the others' probes
        while now() < DURATION:
            t = now()
            await probe(z)
            await asyncio.sleep(max(0, PROBE_S - (now() - t)))
    await asyncio.gather(*(loop(z) for z in ZONES))


async def facility(session):
    if FAULT_AT < 0:
        return
    await asyncio.sleep(max(0, FAULT_AT - now()))
    FAC["feed_a"] = 0; event("feed_a_lost")
    with tracer.start_as_current_span("facility.power_event", attributes={**A, "app.zone": "b", "lab.plc_flaw": PLC_FLAW}) as span:
        if not PLC_FLAW:
            await asyncio.sleep(GEN_START)
            FAC["generator"] = 1; event("generator_started")
            span.add_event("generator_started")
            return
        span.add_event("plc_reads_line_side_of_feed_b", {"lab.voltage_seen": "live"})
        event("generator_not_started", reason="PLC sensed live voltage on the line side of the feed B breaker")
        t_ups = now()
        while now() - t_ups < UPS_S:
            FAC["ups_s"] = round(UPS_S - (now() - t_ups), 1)
            await asyncio.sleep(0.5)
        FAC["ups_s"] = 0; FAC["zone_b_power"] = 0
        span.add_event("ups_exhausted")
        for role in ("app", "cplane"):
            try:
                async with session.post(f"http://{role}-b:8080/power?on=0", timeout=aiohttp.ClientTimeout(total=2)) as r:
                    await r.read()
            except Exception:
                pass
        event("zone_b_dark")
    await asyncio.sleep(STATUS_DELAY)
    STATUS["posted"] = 1; event("status_page_posted", note="lab setting, copied from Google's timestamps")


async def main():
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(limit=0)) as s:
        await asyncio.gather(lb_health(s), users(s), probes(s), facility(s))
    rows = []
    for t in sorted(sec):
        row = {"t": t}
        for z in ZONES:
            b = sec[t].get(z, {"sent": 0, "ok": 0, "err": 0, "lat": []})
            lat = sorted(b["lat"])
            row[z] = {"sent": b["sent"], "ok": b["ok"], "err": b["err"],
                      "err_control": b.get("err_control", 0), "p99": round(lat[int(0.99 * (len(lat) - 1))], 3) if lat else None}
        rows.append(row)
    (OUT / f"{SCEN}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    settings = {k: E(k) for k in ("FAULT_AT", "PLC_FLAW", "UPS_S", "STATUS_DELAY", "USER_RPS", "CONTROL_SHARE", "PROBE_S", "ALERT_AFTER", "MODE")}
    (OUT / f"{SCEN}_events.json").write_text(json.dumps({"scenario": SCEN, "settings": settings, "events": events}, indent=1))
    tp.shutdown(); mp.shutdown()


asyncio.run(main())
