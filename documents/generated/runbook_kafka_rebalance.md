# Runbook: Kafka Partition Rebalance (RUNBOOK-KFK-07)

Audience: On-call platform engineers.

## Procedure
Run `kafka-reassign-partitions.sh --throttle 50000000` during off-peak UTC hours (02:00-06:00 UTC) so inter-broker replication never saturates production NICs.

## Verification
Confirm synthetic health checks return HTTP 200 for 5 consecutive minutes before closing the incident ticket.
