"""One gateway node. Every connection (and every health probe) goes through connection setup, which holds one
shared lock. Our stand-in for the defect: while the lock is held, setup gets slower the more tasks are queued
behind it (beyond DEFECT_THRESHOLD waiters), so a busy node spends longer per connection exactly when it can
least afford it. Below the threshold the node behaves normally. This is a lab model, not Microsoft's code.

Env: SETUP_MS (18) DEFECT_THRESHOLD (6) DEFECT_ALPHA (0.25) SHED_WAITERS (0 = off; reject with 503 when this
many are already waiting) SCENARIO (label only).
"""
import asyncio, contextlib, os, time
from aiohttp import web
from opentelemetry import propagate
from opentelemetry.trace import SpanKind, Status, StatusCode
from otel_setup import setup, BUCKETS

tracer, meter, _, _ = setup("mail-gateway")
SCEN = os.environ.get("SCENARIO", "manual")
BASE = float(os.environ.get("SETUP_MS", "18")) / 1000
THRESH = int(os.environ.get("DEFECT_THRESHOLD", "6"))
ALPHA = float(os.environ.get("DEFECT_ALPHA", "0.25"))
SHED = int(os.environ.get("SHED_WAITERS", "0"))

lock = asyncio.Lock()
state = {"waiting": 0, "inflight": 0}
A = {"app.scenario": SCEN}
lock_wait = meter.create_histogram("app.gateway.lock_wait", unit="s", description="time queued for the setup lock",
                                   explicit_bucket_boundaries_advisory=BUCKETS)
setups = meter.create_counter("app.gateway.setups", description="connection setups finished")
shed = meter.create_counter("app.gateway.shed", description="connections rejected by load shedding")
meter.create_observable_gauge("app.gateway.waiting", [lambda o: [_obs(state["waiting"])]],
                              description="tasks queued for the setup lock")
meter.create_observable_gauge("app.gateway.inflight", [lambda o: [_obs(state["inflight"])]],
                              description="connections in progress")


class _Null:
    def set_attribute(self, *a): pass


def _obs(v):
    from opentelemetry.metrics import Observation
    return Observation(v, A)


async def connection_setup(kind: str):
    span = (lambda n: tracer.start_as_current_span(n)) if kind != "probe" else (lambda n: contextlib.nullcontext(_Null()))
    state["waiting"] += 1
    t0 = time.perf_counter()
    with span("lock.wait") as s:
        try:
            await lock.acquire()
        finally:
            state["waiting"] -= 1
        waited = time.perf_counter() - t0
        s.set_attribute("app.lock.waited_s", round(waited, 4))
    lock_wait.record(waited, {**A, "app.client.kind": kind})
    try:
        queued = state["waiting"]
        hold = BASE * (1 + ALPHA * max(0, queued - THRESH))
        with span("connection.setup") as s:
            s.set_attribute("app.lock.waiters", queued)
            s.set_attribute("app.setup.hold_s", round(hold, 4))
            await asyncio.sleep(hold)
    finally:
        lock.release()
    setups.add(1, {**A, "app.client.kind": kind})


async def connect(req: web.Request):
    kind = req.query.get("kind", "mail")
    ctx = propagate.extract(req.headers)
    with tracer.start_as_current_span("GET /connect", context=ctx, kind=SpanKind.SERVER,
                                      attributes={"app.client.kind": kind}) as span:
        if SHED and state["waiting"] >= SHED:
            shed.add(1, {**A, "app.client.kind": kind})
            span.set_attribute("app.shed", True)
            span.set_status(Status(StatusCode.ERROR, "shed"))
            return web.Response(status=503, text="busy")
        state["inflight"] += 1
        try:
            await connection_setup(kind)
            with tracer.start_as_current_span("mailbox.open"):
                await asyncio.sleep(0.004)
        finally:
            state["inflight"] -= 1
        return web.Response(text="ok")


async def health(req: web.Request):
    await connection_setup("probe")  # the probe needs a connection too, so a jammed node fails it (not traced)
    return web.Response(text="ok")


app = web.Application()
app.add_routes([web.get("/connect", connect), web.get("/health", health)])
if __name__ == "__main__":
    web.run_app(app, port=8080, access_log=None, print=None)
