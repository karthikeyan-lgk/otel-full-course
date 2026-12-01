"""Writes dashboards/gullakpay-ep01.json: the dashboard built in episode 1 (import it in Grafana to compare).
With --stages it also pushes the in-between versions shown in the video to a running Grafana (localhost:3000)."""
import json, sys, urllib.request

DS = {"type": "prometheus", "uid": "prometheus"}
HTTP = 'http_server_request_duration_seconds_count{http_route="/payments"'
ERR = ('100 * (sum(rate(%s, http_response_status_code=~"5.."}[1m])) or vector(0))\n  / sum(rate(%s}[1m]))' % (HTTP, HTTP))
RPS = 'sum(rate(%s}[1m]))' % HTTP
RATIO = ('sum(rate(gullak_payments_total{status="success"%s}[1m]))\n  / sum(rate(gullak_payments_total{status="processing"%s}[1m]))')
AGE = "max by (bank) (gullak_oldest_processing_age_seconds)"
WAIT = "sum by (bank) (gullak_payments_processing)"
P95_BANK = "histogram_quantile(0.95,\n  sum by (bank, le) (rate(gullak_payment_completion_seconds_bucket[1m])))"
P95_ALL = "histogram_quantile(0.95,\n  sum by (le) (rate(gullak_payment_completion_seconds_bucket[1m])))"


def tgt(expr, legend="__auto", ref="A"):
    return {"datasource": DS, "refId": ref, "editorMode": "code", "expr": expr, "legendFormat": legend, "range": True}


def thresholds(*steps):
    return {"mode": "absolute", "steps": [{"color": "green", "value": None}] + [{"color": c, "value": v} for v, c in steps]}


def ts(pid, title, targets, unit, pos, th=None, show_th=False, extra=None, axis=None):
    p = {"id": pid, "type": "timeseries", "title": title, "datasource": DS, "targets": targets, "gridPos": pos,
         "fieldConfig": {"defaults": {"unit": unit, "custom": {"lineWidth": 2, "fillOpacity": 10,
                                                                "thresholdsStyle": {"mode": "line" if show_th else "off"}},
                                      "thresholds": th or thresholds()}, "overrides": []},
         "options": {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                     "tooltip": {"mode": "multi"}}}
    p["fieldConfig"]["defaults"].update(axis or {})
    p.update(extra or {})
    return p


def panels(stage):
    out = [ts(1, "HTTP 5xx error rate · payments", [tgt(ERR, "5xx %")], "percent", {"x": 0, "y": 0, "w": 12, "h": 8},
              thresholds((1, "red")), True, axis={"max": 5}),
           ts(2, "Payment requests / s", [tgt(RPS, "requests / s")], "reqps", {"x": 12, "y": 0, "w": 12, "h": 8})]
    if stage == 1:
        return out
    if stage == 2:
        return out + [ts(3, "Successful / started", [tgt(RATIO % ("", ""), "success / started")], "percentunit",
                         {"x": 0, "y": 8, "w": 24, "h": 8}, axis={"min": 0, "max": 1.1})]
    out.append(ts(3, "Successful / started · bank $bank", [tgt(RATIO % (', bank=~"$bank"', ', bank=~"$bank"'),
                                                               "success / started")],
                  "percentunit", {"x": 0, "y": 8, "w": 8, "h": 8},
                  extra={"repeat": "bank", "repeatDirection": "h", "maxPerRow": 3}, axis={"min": 0, "max": 1.1}))
    out.append({"id": 4, "type": "stat", "title": "Oldest waiting payment", "datasource": DS,
                "targets": [{**tgt(AGE, "Bank {{bank}}"), "range": False, "instant": True}],
                "gridPos": {"x": 0, "y": 16, "w": 12, "h": 8},
                "fieldConfig": {"defaults": {"unit": "s", "decimals": 0,
                                             "thresholds": thresholds((120, "orange"), (300, "red"))}, "overrides": []},
                "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                            "colorMode": "background", "graphMode": "none", "textMode": "value_and_name",
                            "justifyMode": "center", "orientation": "vertical"}})
    out.append(ts(5, "Payments waiting for the bank", [tgt(WAIT, "Bank {{bank}}")], "short",
                  {"x": 12, "y": 16, "w": 12, "h": 8}))
    out.append(ts(6, "p95 completion time", [tgt(P95_BANK, "Bank {{bank}}"), tgt(P95_ALL, "Overall", "B")], "s",
                  {"x": 0, "y": 24, "w": 24, "h": 8}))
    return out


def dashboard(stage, uid, title):
    d = {"uid": uid, "title": title, "schemaVersion": 41, "editable": True, "refresh": "",
         "time": {"from": "now-30m", "to": "now"}, "panels": panels(stage), "templating": {"list": []}}
    if stage >= 3:
        d["templating"]["list"].append({
            "name": "bank", "label": "Bank", "type": "query", "datasource": DS, "refresh": 1, "sort": 1,
            "multi": True, "includeAll": True, "current": {"text": ["All"], "value": ["$__all"]},
            "definition": "label_values(gullak_payments_total,bank)",
            "query": {"qryType": 1, "label": "bank", "metric": "gullak_payments_total",
                      "query": "label_values(gullak_payments_total,bank)", "refId": "PrometheusVariableQueryEditor-VariableQuery"}})
    return d


if __name__ == "__main__":
    final = dashboard(3, "gullakpay-ep01", "GullakPay · payments")
    json.dump(final, open("dashboards/gullakpay-ep01.json", "w"), indent=2)
    print("wrote dashboards/gullakpay-ep01.json")
    if "--stages" in sys.argv:
        for st, uid, title in ((1, "gp-s1", "GullakPay · payments"), (2, "gp-s2", "GullakPay · payments"),
                               (3, "gullakpay-ep01", "GullakPay · payments")):
            body = json.dumps({"dashboard": dashboard(st, uid, title), "overwrite": True}).encode()
            r = urllib.request.urlopen(urllib.request.Request("http://localhost:3000/api/dashboards/db", body,
                                                              {"Content-Type": "application/json"}))
            print(uid, json.load(r)["status"])
