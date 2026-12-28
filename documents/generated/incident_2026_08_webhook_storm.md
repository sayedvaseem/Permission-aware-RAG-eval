# Incident Postmortem: Outbound Webhook Retry Storm (August 28)

Tracking code: ERR-HOOK-3310. Service disruption lasted 54 minutes and impacted enterprise API traffic.

## Root Cause
A misconfigured exponential backoff capped retries at 2 seconds instead of 2 minutes when a large tenant endpoint timed out.

## Remediation and Action Items
Add per-tenant circuit breakers after 15 consecutive 5xx responses and enforce jittered backoff up to 30 minutes.
