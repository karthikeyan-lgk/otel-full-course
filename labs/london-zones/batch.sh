#!/bin/sh
# The four recorded runs (300 lab s each; 1 lab s = 1 real min). Settings not listed use client.py defaults.
set -e
./run.sh normal MODE=sync FAULT_AT=-1
./run.sh plc_ok MODE=sync PLC_FLAW=0
./run.sh sync   MODE=sync PLC_FLAW=1
./run.sh cached MODE=cached PLC_FLAW=1
