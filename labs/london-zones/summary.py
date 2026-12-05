"""One view of a run: per 15 s window and zone, err/sent; then the event times (lab seconds = real minutes)."""
import json, sys
s = sys.argv[1]
rows = [json.loads(l) for l in open(f"out/{s}.jsonl")]
ev = json.load(open(f"out/{s}_events.json"))["events"]
for z in "abc":
    w = {}
    for r in rows:
        a = w.setdefault(r["t"] // 15 * 15, [0, 0]); a[0] += r[z]["err"]; a[1] += r[z]["sent"]
    print(f"{s} zone {z}:", " ".join(f"{k}:{e}/{n}" for k, (e, n) in sorted(w.items())))
print("  events:", [(e["t"], e["event"], e.get("zone", "")) for e in ev])
