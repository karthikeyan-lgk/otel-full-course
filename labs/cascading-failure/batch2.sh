#!/bin/sh
# Second set: more repeats so the fixes are judged against the spread of collapse times (about 70 min).
C="CHAT_RPS=80 FAILOVER_AT=60"
./run.sh S3_rep4            MAINT=1 $C DURATION=420
./run.sh S3_rep5            MAINT=1 $C DURATION=420
./run.sh S4_retries_rep2    MAINT=1 $C DURATION=420 RETRIES=2
./run.sh S4_retries_rep3    MAINT=1 $C DURATION=420 RETRIES=2
./run.sh F1_region_cap_rep2 MAINT=1 $C DURATION=600 FAILOVER_SHARE=0.5
./run.sh F1_region_cap_rep3 MAINT=1 $C DURATION=600 FAILOVER_SHARE=0.5
./run.sh F2_shed_rep2       MAINT=1 $C DURATION=600 SHED_WAITERS=8
./run.sh F2_shed_rep3       MAINT=1 $C DURATION=600 SHED_WAITERS=8
