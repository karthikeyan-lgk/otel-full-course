#!/bin/sh
# usage: ./run.sh <scenario> [KEY=VALUE ...]   fresh zones (MODE etc. apply to them), then one client run
set -e
s=$1; shift
for kv in "$@"; do export "$kv"; done
export SCENARIO=$s
docker compose -p london up -d --force-recreate app-a app-b app-c cplane-a cplane-b cplane-c >/dev/null 2>&1
sleep 4
envs=""; for kv in "$@"; do envs="$envs -e $kv"; done
docker compose -p london --profile run run --rm -e SCENARIO=$s $envs client 2>&1 | { grep '^\[' || true; }
python3 summary.py $s
