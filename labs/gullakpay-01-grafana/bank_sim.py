"""Three simulated partner banks (lab simulation). Each accepts a debit at once (202) and confirms it 1-4 s later
by calling GullakPay back. POST /admin/drop {"bank": "C", "on": true} makes a bank stop sending confirmations."""
import asyncio, random
from aiohttp import web, ClientSession, ClientTimeout

FAIL_RATE = 0.01          # 1 in 100 debits is declined (insufficient balance and the like)
dropping: set[str] = set()


async def confirm(app, body):
    await asyncio.sleep(random.uniform(1.0, 4.0))
    if body["bank"] in dropping:
        return                                   # the bank's confirmation never arrives
    result = "FAILED" if random.random() < FAIL_RATE else "SUCCESS"
    try:
        async with app["http"].post(body["callback_url"], json={"id": body["id"], "result": result}) as r:
            await r.read()
    except Exception:
        pass


async def debit(request):
    body = await request.json()
    asyncio.get_running_loop().create_task(confirm(request.app, body))
    return web.json_response({"accepted": True}, status=202)


async def drop(request):
    body = await request.json()
    (dropping.add if body.get("on") else dropping.discard)(body["bank"])
    return web.json_response({"dropping": sorted(dropping)})


async def on_start(app):
    app["http"] = ClientSession(timeout=ClientTimeout(total=5))


app = web.Application()
app.add_routes([web.post("/debit", debit), web.post("/admin/drop", drop)])
app.on_startup.append(on_start)

if __name__ == "__main__":
    web.run_app(app, port=8081, access_log=None)
