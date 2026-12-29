# Production Incident Compendium & November 14 Outage Postmortem

**Document ID:** `outage_postmortem` | **Audience:** `team:engineering`, `user:isha` | **Severity:** SEV-1

## 1. Executive Summary — November 14 Outage (`ERR-KAFKA-4092`)
On **November 14, 2026 at 14:12 UTC**, Acme Cloud experienced a **47-minute partial API degradation** affecting ingestion webhooks and enterprise search indexing in `us-east-1`. Error telemetry spiked under code **`ERR-KAFKA-4092` (`ConsumerGroupRebalanceTimeout`)**, resulting in HTTP 503 responses for 18% of write traffic. Zero customer data was lost and read-only permission checks stayed available via cached replicas.

## 2. Timeline & Root Cause Analysis
- **14:09 UTC:** Automated BGP route-table maintenance coincided with a misconfigured **DNS failover TTL** and an unplanned broker JVM GC pause, triggering a cascading **Kafka consumer-group rebalance storm** (`ERR-KAFKA-4092`).
- **14:24 UTC:** On-call engineers identified partition lock contention (`max.poll.interval.ms` too low under burst load) and disabled aggressive rebalance triggers.
- **14:59 UTC:** Consumer lag cleared across all 48 partitions and error rates returned below 0.01%.

Root cause was a combination of **unpinned consumer session timeouts during DNS failover** and missing circuit-breakers on retry queues during rebalance bursts.

## 3. Corrective Action Items
1. Increase Kafka `session.timeout.ms` and enable cooperative sticky assignment across all ingestion workers (Owner: Chen, Due: Nov 25).
2. Add synthetic DNS failover chaos tests to staging pre-release gates (Owner: Divya, Due: Dec 5).
3. Publish status-page customer advisory templates and share postmortem summary with Account Executive **Isha** for impacted Enterprise accounts.

## 4. Related Q3–Q4 Micro-Incidents (Redis OOM & Webhook Storm)
Earlier in Q3, an unbounded rate-limiter cache key pattern caused a brief **Redis OOM (`ERR-REDIS-OOM`)** resolved by enforcing `allkeys-lru` eviction and 24h key TTLs. Separately, a customer webhook endpoint returning slow `302` redirects caused retry queue saturation (`ERR-HOOK-504`), fixed by disabling redirects and clamping webhook timeouts to `5 seconds`.
