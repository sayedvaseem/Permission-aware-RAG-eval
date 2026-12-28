# Incident Postmortem: Internal DNS Resolver Flap (July 19)

Tracking code: ERR-DNS-5501. Service disruption lasted 19 minutes and impacted enterprise API traffic.

## Root Cause
CoreDNS pods in us-east-1a hit conntrack table exhaustion at 131,072 entries during an autoscaling burst.

## Remediation and Action Items
Raise nf_conntrack_max to 524,288 on worker nodes and enable NodeLocal DNSCache across all clusters.
