"""Per run: when the warning signal fired vs when users felt it. Reads Prometheus (localhost:9090) + out/*.jsonl.

Warning = lock-wait p95 (all nodes, 30 s window) at least 2x its pre-failover median for 3 checks in a row (15 s).
Users felt it = user p99 (30 s window) above 1 s. Times are seconds after the failover. Writes out/summary.json.
"""
import json, statistics as st, sys, time, urllib.parse, urllib.request
from pathlib import Path

OUT = Path(__file__).parent / "out"
P = "http://localhost:9090/api/v1/query_range?"


def series(expr, start, end, step=5):
    r = json.load(urllib.request.urlopen(P + urllib.parse.urlencode({"query": expr, "start": start, "end": end, "step": step})))
    res = r["data"]["result"]
    return [(float(t), float(v)) for t, v in res[0]["values"]] if res else []


def run_window(s):
    v = series(f'max(app_lb_healthy_nodes{{app_scenario="{s}"}})', time.time() - 6 * 3600, time.time(), 5)
    return (v[0][0], v[-1][0]) if v else (None, None)


def first(points, cond, need=1):
    streak = 0
    for t, v in points:
        streak = streak + 1 if cond(v) else 0
        if streak >= need:
            return t
    return None


def one(s):
    a, b = run_window(s)
    if a is None:
        return None
    fo = series(f'max(app_failover_active{{app_scenario="{s}"}})', a, b)
    t_fail = first(fo, lambda v: v == 1)
    lw = series(f'histogram_quantile(0.95, sum by (le) (rate(app_gateway_lock_wait_seconds_bucket{{app_scenario="{s}",app_client_kind!="probe"}}[30s])))', a, b)
    p99 = series(f'histogram_quantile(0.99, sum by (le) (rate(app_user_latency_seconds_bucket{{app_scenario="{s}"}}[30s])))', a, b)
    rows = [json.loads(l) for l in open(OUT / f"{s}.jsonl")]
    ev = json.load(open(OUT / f"{s}_events.json"))["events"]
    base = st.median([v for t, v in lw if t_fail and a + 30 < t < t_fail and v == v]) if t_fail else None
    after = [(t, v) for t, v in lw if t_fail and t >= t_fail]
    warn = first(after, lambda v: v == v and v >= 2 * base, 3) if base else None
    felt = first([(t, v) for t, v in p99 if not t_fail or t >= t_fail], lambda v: v == v and v > 1)
    rel = lambda t: round(t - t_fail, 0) if (t and t_fail) else None
    T0 = a  # client second 0 ~ first metric point; node events use client clock, so report them as client seconds
    downs = [e["t"] for e in ev if e["event"] == "down"]
    sent = sum(r["sent"] for r in rows); err = sum(r["err"] for r in rows)
    return {"run": s, "lock_wait_p95_before_s": round(base, 4) if base else None,
            "lock_wait_p95_after_median_s": round(st.median([v for t, v in after if v == v and t < (felt or b)]), 4) if after else None,
            "warning_s_after_failover": rel(warn), "users_felt_s_after_failover": rel(felt),
            "lead_s": round(felt - warn) if (warn and felt) else None,
            "first_node_down_client_s": downs[0] if downs else None,
            "all_down_within_s": round(downs[min(5, len(downs) - 1)] - downs[0], 1) if len(downs) >= 6 else None,
            "requests": sent, "errors": err, "max_p99_s": max((r["p99"] or 0) for r in rows)}


if __name__ == "__main__":
    runs = sys.argv[1:] or sorted(p.stem for p in OUT.glob("*.jsonl"))
    S = [x for x in (one(s) for s in runs) if x]
    for x in S:
        print(x)
    (OUT / "summary.json").write_text(json.dumps(S, indent=1))
