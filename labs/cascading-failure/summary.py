"""One-line view of a run: per 15 s window sent/ok/err/p99, and the node down/up times."""
import json, sys
s = sys.argv[1]
rows = [json.loads(l) for l in open(f"out/{s}.jsonl")]
ev = json.load(open(f"out/{s}_events.json"))["events"]
w = {}
for r in rows:
    k = r["t"] // 15 * 15; a = w.setdefault(k, {"sent": 0, "ok": 0, "err": 0, "p99": 0})
    for f in ("sent", "ok", "err"): a[f] += r[f]
    a["p99"] = max(a["p99"], r["p99"] or 0)
print(s, " ".join(f"{k}:{a['err']}/{a['sent']}@{a['p99']:.2f}" for k, a in sorted(w.items())))
print("  events", [(e["t"], e["event"]) for e in ev])
