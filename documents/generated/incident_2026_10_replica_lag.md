# Incident Postmortem: Postgres Read-Replica Lag Spike (October 9)

Tracking code: ERR-REPL-8840. Service disruption lasted 42 minutes and impacted enterprise API traffic.

## Root Cause
A long-running analytical export held a snapshot on replica-03 for 38 minutes, blocking WAL replay and returning stale reads.

## Remediation and Action Items
Route analytical exports to dedicated replica-04 and enforce max_standby_streaming_delay of 30 seconds.
