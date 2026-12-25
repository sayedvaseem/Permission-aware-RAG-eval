Outage postmortem for November 14. The platform was unavailable for 47 minutes.

Root cause: an internal TLS certificate expired on the gateway and automatic renewal had been silently failing for three weeks. Customers saw 503 errors during the incident.

Action items: add certificate expiry alerts with a 30 day warning, test renewal in staging every month, and write a runbook for emergency certificate rotation. Isha from Sales received this report to prepare customer communication.
