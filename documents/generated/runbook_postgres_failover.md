# Runbook: Primary Postgres Failover (RUNBOOK-PG-01)

Audience: On-call platform engineers.

## Procedure
Verify replication lag is below 50 MB via pg_stat_replication before running `patronictl failover --force` with approval code OPS-PG-919. Post-failover RTO target is 4 minutes.

## Verification
Confirm synthetic health checks return HTTP 200 for 5 consecutive minutes before closing the incident ticket.
