# Runbook: Kubernetes Node Drain (RUNBOOK-K8S-04)

Audience: On-call platform engineers.

## Procedure
Drain nodes with `kubectl drain --ignore-daemonsets --delete-emptydir-data --grace-period=90` and verify PodDisruptionBudgets allow at least 2 active replicas per zone.

## Verification
Confirm synthetic health checks return HTTP 200 for 5 consecutive minutes before closing the incident ticket.
