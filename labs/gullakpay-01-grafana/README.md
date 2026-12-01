# GullakPay lab, episode 1: Grafana + Prometheus + OpenTelemetry

GullakPay is a fictional UPI-style payments app (lab simulation, not a real company). One payments API, three
simulated partner banks that confirm each debit 1-4 s later by calling back, and steady customer traffic. The API
never fails when a bank goes quiet: the payment just stays PROCESSING. You build the Grafana dashboard that shows it.

```sh
docker compose -p gullak up -d --build          # Grafana :3000 (no login), Prometheus :9090
curl -XPOST localhost:8081/admin/drop -d '{"bank":"C","on":true}'    # Bank C stops confirming
curl -XPOST localhost:8081/admin/drop -d '{"bank":"C","on":false}'   # ...and starts again
./run.sh && python3 analyze.py                   # the recorded 30-minute run + its numbers
docker compose -p gullak down -v
```

Metrics (OpenTelemetry SDK -> OTLP -> Collector -> Prometheus OTLP receiver), in `payments_api.py`:
`gullak_payments_total{bank,status}`, `gullak_payment_completion_seconds` (histogram), gauges
`gullak_payments_processing{bank}` and `gullak_oldest_processing_age_seconds{bank}`, and
`http_server_request_duration_seconds{http_route,http_response_status_code}`.

## Results (2026-11-29, `out/incident_summary.json`)

30 min, 20 payments/s (36,000), bank share 50/30/20. Bank C stops confirming at 5:00, starts again at 25:00.

| | value |
|---|---|
| HTTP responses | 36,000 of 36,000 were 202; 5xx ratio 0 the whole run |
| payments confirmed per payment started | 0.99 before, 0.789 during the outage |
| confirmations per second | 19.7 before, 15.9 during (Bank C 3.6 -> 0) |
| Bank C payments waiting | up to 4,876 (A and B never above 34) |
| oldest waiting Bank C payment | crossed 2 min 133 s after the drop, 5 min after 313 s, peaked at 25.4 min |
| p95 completion time | 4.71 s before and 4.71 s during (stuck payments never complete, so they are never recorded); Bank C's p95 = no data |
| after Bank C recovers | its 4,858 payments started during the outage stay PROCESSING (nothing retries them) |
