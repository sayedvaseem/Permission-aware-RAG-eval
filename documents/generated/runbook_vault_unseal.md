# Runbook: HashiCorp Vault Emergency Unseal (RUNBOOK-SEC-02)

Audience: On-call platform engineers.

## Procedure
Unsealing a sealed Vault cluster requires a quorum of 3 out of 5 Shamir key shards held by on-call staff engineers and security leads.

## Verification
Confirm synthetic health checks return HTTP 200 for 5 consecutive minutes before closing the incident ticket.
