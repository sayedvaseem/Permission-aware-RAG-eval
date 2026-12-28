# Incident Postmortem: Kafka Consumer Lag (March 12)

Tracking code: ERR-KAFKA-4092. Service disruption lasted 73 minutes and impacted enterprise API traffic.

## Root Cause
events-ingestor consumer group stalled after a broker disk reached 94 percent utilization during a replay backfill.

## Remediation and Action Items
Set broker disk alert threshold to 75 percent and cap replay backfill throughput at 40 MB/s.
