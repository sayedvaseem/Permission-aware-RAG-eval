# Incident Postmortem: Redis Session Eviction (May 4)

Tracking code: ERR-REDIS-2018. Service disruption lasted 31 minutes and impacted enterprise API traffic.

## Root Cause
session-cache-02 exhausted its 32 GB maxmemory limit when a retry bug wrote unexpiring idempotency keys.

## Remediation and Action Items
Enforce a mandatory 24-hour TTL on idempotency keys and split session cache from rate-limit counters.
