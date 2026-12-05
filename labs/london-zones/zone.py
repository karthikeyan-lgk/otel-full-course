"""One zone's service: ROLE=app (what users call) or ROLE=cplane (the control-plane stand-in: config and leases).

Lab stand-in, not Google's systems. The control plane has one leader replica, in zone B (CPLANE_LEADER). Replicas in
zones A and C copy the leader's config every REPL_S seconds and keep serving their last copy if the leader goes away.
Requests are "data" (served from the zone, no lease) or "control" (needs a lease from the control plane).
App MODE:
  sync    every request looks up its lease on the leader, synchronously (zone A and C call across into zone B)
  cached  every request reads the replica in its own zone (no cross-zone call on the hot path)
POST /power?on=0 is the facility losing power: from then on the process accepts connections but never answers,
which is what a caller sees when the machines behind an address are dark (its call times out).
"""
import asyncio, os, time
from aiohttp import web, ClientSession, ClientTimeout
from opentelemetry import propagate, trace
from opentelemetry.trace import SpanKind, Status, StatusCode
from otel_setup import setup, BUCKETS

E = os.environ.get
ROLE, ZONE, MODE = E("ROLE", "app"), E("ZONE", "a"), E("MODE", "sync")
LEADER = E("CPLANE_LEADER", "b")
CP_TIMEOUT, REPL_S = float(E("CP_TIMEOUT", "2")), float(E("REPL_S", "5"))
SCEN = E("SCENARIO", "manual")
tracer, meter, tp, mp = setup(f"{ROLE}", sample=1.0)
powered = True
config = {"version": 1, "from": LEADER, "copied_at": time.time()}
A = {"app.scenario": SCEN, "app.zone": ZONE}

cp_calls = meter.create_counter("app.cplane.calls", description="control-plane lookups by source zone, target zone and result")
cp_dur = meter.create_histogram("app.cplane.duration", unit="s", description="control-plane lookup time",
                                explicit_bucket_boundaries_advisory=BUCKETS)


async def dark():
    """A dark machine never answers; the caller's own timeout decides how long it waits."""
    await asyncio.sleep(3600)


async def power(req):
    global powered
    powered = req.query.get("on", "1") == "1"
    return web.json_response({"zone": ZONE, "role": ROLE, "powered": powered})


async def health(req):
    if not powered:
        await dark()
    return web.json_response({"ok": True})


async def lease(req):  # control plane
    if not powered:
        await dark()
    await asyncio.sleep(0.004)
    return web.json_response(config)


async def replicate(app):  # replicas in non-leader zones copy the leader's config
    async def loop():
        async with ClientSession(timeout=ClientTimeout(total=CP_TIMEOUT)) as s:
            while True:
                await asyncio.sleep(REPL_S)
                if not powered or ZONE == LEADER:
                    continue
                try:
                    async with s.get(f"http://cplane-{LEADER}:8080/lease") as r:
                        config.update(await r.json(), copied_at=time.time())
                except Exception:
                    pass  # keep serving the last copy
    if ROLE == "cplane":
        app["repl"] = asyncio.create_task(loop())


async def handle(req):  # app
    if not powered:
        await dark()
    ctx = propagate.extract(req.headers)
    target = LEADER if MODE == "sync" else ZONE
    kind = req.query.get("kind", "control")  # data reads need no lease; control operations (create, change) do
    with tracer.start_as_current_span("app.handle", context=ctx, kind=SpanKind.SERVER,
                                      attributes={**A, "app.request.kind": kind}):
        if kind == "data":
            await asyncio.sleep(0.003)
            return web.json_response({"ok": True, "zone": ZONE})
        t0 = time.perf_counter()
        attrs = {**A, "app.cplane.source_zone": ZONE, "app.cplane.target_zone": target,
                 "app.cplane.cross_zone": target != ZONE}
        with tracer.start_as_current_span("cplane.lookup", kind=SpanKind.CLIENT, attributes=attrs) as span:
            headers = {}
            propagate.inject(headers)
            try:
                async with req.app["http"].get(f"http://cplane-{target}:8080/lease", headers=headers) as r:
                    await r.read()
                result = "ok"
            except (asyncio.TimeoutError, Exception) as e:
                result = "timeout" if isinstance(e, asyncio.TimeoutError) else "error"
                span.set_status(Status(StatusCode.ERROR, f"lease lookup in zone {target}: {result}"))
            span.set_attribute("app.cplane.result", result)
        dt = time.perf_counter() - t0
        cp_calls.add(1, {**attrs, "app.cplane.result": result})
        cp_dur.record(dt, {**attrs, "app.cplane.result": result})
        if result != "ok":
            return web.json_response({"error": f"no lease from zone {target}"}, status=503)
        return web.json_response({"ok": True, "zone": ZONE})


async def start(app):
    app["http"] = ClientSession(timeout=ClientTimeout(total=CP_TIMEOUT))


async def stop(app):
    await app["http"].close()
    tp.shutdown(); mp.shutdown()


app = web.Application()
app.on_startup.extend([start, replicate])
app.on_cleanup.append(stop)
app.router.add_post("/power", power)
app.router.add_get("/health", health)
app.router.add_get("/lease", lease)
app.router.add_get("/req", handle)
web.run_app(app, port=8080, print=None)
