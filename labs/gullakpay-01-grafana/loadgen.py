"""Steady customer traffic: RATE payments per second for DURATION seconds, bank share 50/30/20 (A/B/C), amounts Rs 100-5,000.
Writes one JSON line per payment to out/<RUN>.jsonl (ground truth for the numbers on screen)."""
import asyncio, json, os, random, time
from aiohttp import ClientSession, ClientTimeout

API = os.environ.get("API_URL", "http://payments-api:8080")
RATE = float(os.environ.get("RATE", "20"))
DURATION = int(os.environ.get("DURATION", "600"))
RUN = os.environ.get("RUN", "manual")


async def pay(s, log):
    bank = random.choices(["A", "B", "C"], weights=[50, 30, 20])[0]
    t0 = time.time()
    try:
        async with s.post(f"{API}/payments", json={"bank": bank, "amount": random.randint(100, 5000)}) as r:
            body = await r.json()
            log.write(json.dumps({"t": round(t0, 3), "bank": bank, "http": r.status, "id": body.get("id")}) + "\n")
    except Exception as e:
        log.write(json.dumps({"t": round(t0, 3), "bank": bank, "http": 0, "error": type(e).__name__}) + "\n")


async def main():
    os.makedirs("out", exist_ok=True)
    with open(f"out/{RUN}.jsonl", "w") as log:
        async with ClientSession(timeout=ClientTimeout(total=10)) as s:
            start, n, tasks = time.time(), 0, set()
            while time.time() - start < DURATION:
                n += 1
                t = asyncio.create_task(pay(s, log)); tasks.add(t); t.add_done_callback(tasks.discard)
                await asyncio.sleep(max(0, start + n / RATE - time.time()))
            await asyncio.gather(*tasks)


if __name__ == "__main__":
    asyncio.run(main())
