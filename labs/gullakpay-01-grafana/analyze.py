"""Numbers for the episode, from Prometheus + out/incident.jsonl. Run after ./run.sh while the stack is still up.
Writes out/incident_summary.json."""
import json, urllib.parse, urllib.request
from collections import Counter
from datetime import datetime

PROM = "http://localhost:9090/api/v1/"
ev = {l.split(" ", 1)[1].strip(): datetime.fromisoformat(l.split(" ", 1)[0].replace("Z", "+00:00")).timestamp()
      for l in open("out/incident_events.txt")}
t0, drop, back, end = ev["load start"], ev["bank C stops confirming"], ev["bank C confirms again"], ev["load end"]


def rng(q, start=t0, stop=end, step=15):
    u = PROM + "query_range?" + urllib.parse.urlencode({"query": q, "start": start, "end": stop, "step": step})
    return json.load(urllib.request.urlopen(u))["data"]["result"]


def series(q, **k):
    return {tuple(sorted(r["metric"].items())): [(float(t), float(v)) for t, v in r["values"]] for r in rng(q, **k)}


out = {"events_s_after_start": {k: round(v - t0) for k, v in ev.items()}}
# 1. the "all green" panels
err = rng('sum(rate(http_server_request_duration_seconds_count{http_response_status_code=~"5.."}[1m]))'
          ' / sum(rate(http_server_request_duration_seconds_count[1m]))')
out["http_5xx_ratio_max"] = max((float(v) for r in err for _, v in r["values"]), default=0.0)
rps = rng('sum(rate(http_server_request_duration_seconds_count{http_route="/payments"}[1m]))')
vals = [float(v) for r in rps for _, v in r["values"]]
out["payments_per_s_min_max"] = [round(min(vals), 1), round(max(vals), 1)] if vals else None
# 2. success share of finished payments, before vs during
def ratio(a, b):
    q = ('sum(increase(gullak_payments_total{status="success"}[%ds] @ %d)) / sum(increase(gullak_payments_total{status="processing"}[%ds] @ %d))'
         % (b - a, b, b - a, b))
    r = json.load(urllib.request.urlopen(PROM + "query?" + urllib.parse.urlencode({"query": q, "time": b})))["data"]["result"]
    return round(float(r[0]["value"][1]), 3) if r else None
out["success_per_started_before"] = ratio(int(t0 + 60), int(drop))
out["success_per_started_during"] = ratio(int(drop + 60), int(back))
# 3. waiting per bank + oldest age per bank, peaks and when they crossed thresholds
wait = series("sum by (bank) (gullak_payments_processing)")
age = series("max by (bank) (gullak_oldest_processing_age_seconds)")
for name, s in (("processing", wait), ("oldest_age_s", age)):
    out[name + "_peak"] = {dict(k)["bank"]: round(max(v for _, v in pts), 1) for k, pts in s.items()}
for k, pts in age.items():
    b = dict(k)["bank"]
    for thr in (120, 300):
        hit = next((t for t, v in pts if v >= thr), None)
        out.setdefault("oldest_age_crossed_s_after_drop", {}).setdefault(b, {})[thr] = round(hit - drop) if hit else None
# processing for bank C at the moment it comes back, and 5 min after (old ones never get a callback)
for label, t in (("at_restore", back), ("at_end", end)):
    r = json.load(urllib.request.urlopen(PROM + "query?" + urllib.parse.urlencode(
        {"query": "sum by (bank) (gullak_payments_processing)", "time": t})))["data"]["result"]
    out["processing_" + label] = {x["metric"]["bank"]: float(x["value"][1]) for x in r}
# 4. p95 completion by bank, before the drop (the supporting panel)
r = json.load(urllib.request.urlopen(PROM + "query?" + urllib.parse.urlencode({"query":
    "histogram_quantile(0.95, sum by (bank, le) (rate(gullak_payment_completion_seconds_bucket[%ds])))" % int(drop - t0 - 30),
    "time": drop})))["data"]["result"]
out["p95_completion_s_before"] = {x["metric"]["bank"]: round(float(x["value"][1]), 2) for x in r}
# 4b. p95 completion during the outage (overall + by bank): payments that never finish are never recorded
def p95(by, t, win):
    q = "histogram_quantile(0.95, sum by (%sle) (rate(gullak_payment_completion_seconds_bucket[%ds])))" % (by, win)
    r = json.load(urllib.request.urlopen(PROM + "query?" + urllib.parse.urlencode({"query": q, "time": t})))["data"]["result"]
    return {x["metric"].get("bank", "all"): float(x["value"][1]) for x in r}
out["p95_completion_s_overall_before"] = round(p95("", drop, int(drop - t0 - 30))["all"], 2)
out["p95_completion_s_overall_during"] = round(p95("", back, int(back - drop - 60))["all"], 2)
out["p95_completion_s_by_bank_during_5m"] = {k: (None if v != v else round(v, 2)) for k, v in p95("bank, ", drop + 900, 300).items()}
# 5. ground truth from the client log
rows = [json.loads(l) for l in open("out/incident.jsonl")]
out["client_payments"] = len(rows)
out["client_http_status"] = dict(Counter(r["http"] for r in rows))
out["client_by_bank"] = dict(Counter(r["bank"] for r in rows))
out["bank_c_started_during_drop"] = sum(1 for r in rows if r["bank"] == "C" and drop <= r["t"] < back)
json.dump(out, open("out/incident_summary.json", "w"), indent=1)
print(json.dumps(out, indent=1))
