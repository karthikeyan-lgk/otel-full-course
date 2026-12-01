"""GullakPay payments-api (lab simulation, not a real company).

POST /payments        -> creates a payment, asks the bank to debit, answers 202 with status PROCESSING
POST /callbacks       -> the bank's confirmation: SUCCESS or FAILED
GET  /payments/{id}   -> current status
The API never fails when a bank goes quiet: the payment just stays PROCESSING.
"""
import os, time, uuid
from aiohttp import web, ClientSession, ClientTimeout
from opentelemetry.metrics import Observation
from otel_setup import setup_metrics

BANK_URL = os.environ.get("BANK_URL", "http://bank-sim:8081")
SELF_URL = os.environ.get("SELF_URL", "http://payments-api:8080")
BANKS = ["A", "B", "C"]

meter = setup_metrics("payments-api")

# --- the OpenTelemetry metrics this episode is about ---------------------------------------------
payments = meter.create_counter(
    "gullak.payments", description="Payments by bank and status (each state change counts once)")
completion = meter.create_histogram(
    "gullak.payment.completion", unit="s", description="Time from created to a final status",
    explicit_bucket_boundaries_advisory=[0.5, 1, 2, 3, 5, 10, 30, 60, 120, 300, 600])
http_duration = meter.create_histogram(
    "http.server.request.duration", unit="s", description="HTTP server request duration")

processing: dict[str, tuple[str, float]] = {}   # payment id -> (bank, created_at)


def waiting(options):
    """How many payments are PROCESSING right now, per bank."""
    counts = {b: 0 for b in BANKS}
    for bank, _ in processing.values():
        counts[bank] += 1
    return [Observation(v, {"bank": b}) for b, v in counts.items()]


def oldest_age(options):
    """Age in seconds of the oldest PROCESSING payment, per bank (0 when none is waiting)."""
    now, age = time.time(), {b: 0.0 for b in BANKS}
    for bank, created in processing.values():
        age[bank] = max(age[bank], now - created)
    return [Observation(v, {"bank": b}) for b, v in age.items()]


meter.create_observable_gauge("gullak.payments.processing", [waiting],
                              description="Payments waiting for the bank right now")
meter.create_observable_gauge("gullak.oldest_processing_age", [oldest_age], unit="s",
                              description="How long the oldest waiting payment has waited")
# -------------------------------------------------------------------------------------------------

status_of: dict[str, str] = {}


@web.middleware
async def record_http(request, handler):
    start = time.perf_counter()
    code = 500
    try:
        resp = await handler(request)
        code = resp.status
        return resp
    finally:
        route = request.match_info.route.resource.canonical if request.match_info.route.resource else "other"
        http_duration.record(time.perf_counter() - start, {
            "http.request.method": request.method, "http.route": route, "http.response.status_code": code})


async def create_payment(request):
    body = await request.json()
    bank = body.get("bank") if body.get("bank") in BANKS else "A"
    pid = uuid.uuid4().hex[:12]
    processing[pid] = (bank, time.time())
    status_of[pid] = "PROCESSING"
    payments.add(1, {"bank": bank, "status": "processing"})
    async with request.app["http"].post(f"{BANK_URL}/debit", json={
            "id": pid, "bank": bank, "amount": body.get("amount", 0),
            "callback_url": f"{SELF_URL}/callbacks"}) as r:
        if r.status != 202:
            raise web.HTTPBadGateway()
    return web.json_response({"id": pid, "status": "PROCESSING"}, status=202)


async def callback(request):
    body = await request.json()
    pid, result = body["id"], body["result"]
    entry = processing.pop(pid, None)
    if entry:
        bank, created = entry
        status = "success" if result == "SUCCESS" else "failed"
        status_of[pid] = status.upper()
        payments.add(1, {"bank": bank, "status": status})
        completion.record(time.time() - created, {"bank": bank, "status": status})
    return web.json_response({"ok": True})


async def get_payment(request):
    pid = request.match_info["id"]
    return web.json_response({"id": pid, "status": status_of.get(pid, "UNKNOWN")})


async def on_start(app):
    app["http"] = ClientSession(timeout=ClientTimeout(total=5))


async def on_stop(app):
    await app["http"].close()


app = web.Application(middlewares=[record_http])
app.add_routes([web.post("/payments", create_payment), web.post("/callbacks", callback),
                web.get("/payments/{id}", get_payment)])
app.on_startup.append(on_start)
app.on_cleanup.append(on_stop)

if __name__ == "__main__":
    web.run_app(app, port=8080, access_log=None)
