# RFC-044: Zero-Downtime Schema Migrations

Document ID: RFC-044. Status: Approved for Q4 implementation by Platform Architecture.

## 1. Problem Statement and Context
Our platform continues to scale across eight primary microservices, and expand-and-contract rollouts, dual writes, and lock-timeout guards on production Postgres tables has become a recurring operational bottleneck. During peak traffic windows on Tuesdays and Thursdays, tail latency increases noticeably whenever downstream dependencies experience minor jitter or partial degradation. Previously, each service team implemented ad-hoc timeouts, retry policies, and operational scripts independently, which produced inconsistent failure modes during incident response.

## 2. Design Alternatives Considered
We evaluated three candidate designs over a four-week proof of concept in staging. Option A relied on manual configuration flags stored in environment variables and deployed via rolling restarts; while simple, it lacked runtime observability and created multi-minute blind spots during rollouts. Option B introduced a centralized control plane backed by Postgres polling every 60 seconds, which added unnecessary database connection pressure during cluster scale-outs. Option C combines lightweight local state with asynchronous control-plane updates, keeping the hot path free of blocking network hops while preserving deterministic auditability for SREs.

## 3. Final Specification and Rollout Parameters
The engineering steering group selected Option C for RFC-044. Every DDL migration must set lock_timeout to 1500ms and run backfill batches capped at 2,500 rows per transaction. Canary rollouts will begin in staging on November 1, followed by 10 percent production traffic for 72 hours before full cluster activation. Dashboards in Grafana under folder platform-rfc-044 track p99 overhead, saturation, and fallback triggers.
