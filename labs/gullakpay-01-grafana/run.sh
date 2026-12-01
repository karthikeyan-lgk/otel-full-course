#!/usr/bin/env bash
# The recorded incident run: 30 min of steady payments; Bank C stops confirming at 5:00 and starts again at 25:00.
# Usage: ./run.sh   (fresh Prometheus each time; events with UTC times go to out/incident_events.txt)
set -euo pipefail
cd "$(dirname "$0")"
P="docker compose -p gullak"
$P down -v --remove-orphans >/dev/null 2>&1 || true
$P build -q
$P up -d payments-api bank-sim collector prometheus grafana
sleep 20
: > out/incident_events.txt
echo "$(date -u +%FT%TZ) load start" >> out/incident_events.txt
RUN=incident DURATION=1800 $P up -d loadgen
sleep 300
curl -s -XPOST localhost:8081/admin/drop -d '{"bank":"C","on":true}' >/dev/null
echo "$(date -u +%FT%TZ) bank C stops confirming" >> out/incident_events.txt
sleep 1200
curl -s -XPOST localhost:8081/admin/drop -d '{"bank":"C","on":false}' >/dev/null
echo "$(date -u +%FT%TZ) bank C confirms again" >> out/incident_events.txt
sleep 330
echo "$(date -u +%FT%TZ) load end" >> out/incident_events.txt
