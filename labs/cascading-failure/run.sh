#!/bin/sh
# usage: ./run.sh <scenario> [KEY=VALUE ...]   fresh gateways (and their gateway-side settings), then one client run
set -e
s=$1; shift
for kv in "$@"; do export "$kv"; done
export SCENARIO=$s
docker compose -p cascade up -d --force-recreate gateway >/dev/null 2>&1
sleep 4
envs=""; for kv in "$@"; do envs="$envs -e $kv"; done
docker compose -p cascade --profile run run --rm -e SCENARIO=$s $envs client 2>&1 | grep '^\['
python3 summary.py $s
