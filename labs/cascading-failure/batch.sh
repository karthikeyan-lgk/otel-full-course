#!/bin/sh
# All recorded runs (about 70 min). Client-side knobs only, except SHED_WAITERS (gateway side).
C="CHAT_RPS=80 FAILOVER_AT=60"
./run.sh S1_maint_only      MAINT=1 FAILOVER_AT=-1 DURATION=300
./run.sh S2_failover_only   MAINT=0 $C DURATION=420
./run.sh S3_rep1            MAINT=1 $C DURATION=420
./run.sh S3_rep2            MAINT=1 $C DURATION=420
./run.sh S3_rep3            MAINT=1 $C DURATION=420
./run.sh S4_retries         MAINT=1 $C DURATION=420 RETRIES=2
./run.sh F1_region_cap      MAINT=1 $C DURATION=420 FAILOVER_SHARE=0.5
./run.sh F2_shed            MAINT=1 $C DURATION=420 SHED_WAITERS=8
./run.sh R0_failback        MAINT=1 $C DURATION=480 FAILBACK_AT=300
# R1_failback_ramp (RAMP_S=30) left out: a client bug started rejoining nodes at 5% weight, so that run is invalid
