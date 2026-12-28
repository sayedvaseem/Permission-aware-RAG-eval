# Runbook: Edge CDN Emergency Cache Purge (RUNBOOK-CDN-09)

Audience: On-call platform engineers.

## Procedure
Use surrogate-key invalidation (`POST /purge/tag`) rather than wildcard purge; full wildcard purges spike origin load by 6x and require VP Engineering sign-off.

## Verification
Confirm synthetic health checks return HTTP 200 for 5 consecutive minutes before closing the incident ticket.
