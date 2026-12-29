# Acme Cloud Platform Architecture & Core Infrastructure RFCs

**Document ID:** `platform_architecture` | **Audience:** `team:engineering` | **Owner:** Staff Infrastructure

## 1. Regional Topology & Multi-Region Deployment Plan
Production traffic today terminates in `us-east-1` behind an Anycast edge proxy, backed by PostgreSQL 16 (primary + two read replicas), a 6-broker Kafka cluster, and Redis Cluster for distributed rate-limiting and session state.

Our **multi-region deployment plan** targets active-active failover across **`us-east-1` and `eu-west-1` by Q4 2026**, reducing transatlantic API latency for European enterprise tenants from 140 ms to under 35 ms and isolating regional data residency to satisfy GDPR enterprise clauses. Regional databases will replicate metadata asynchronously with strict tenant-home pinning enforced at the API gateway layer.

## 2. RFC-041: Zero-Trust Internal Service Mesh (gRPC + mTLS)
All internal microservice calls between Ingestion, Policy Engine, and Query Workers use mutual TLS (mTLS) rotated automatically every **24 hours** via SPIFFE/SPIRE workload identities. Plaintext HTTP inside the Kubernetes cluster is blocked by Cilium `NetworkPolicy` defaults. Service-to-service authorization asserts short-lived caller claims rather than trusting forwarded headers.

## 3. RFC-042: Distributed Gateway Rate Limiter
To protect downstream vector indices and LLM inference gateways from noisy tenants, the edge proxy runs a **Redis-backed sliding-window token bucket** keyed by `tenant_id` and `route_tier`. Burst spikes up to 2x provisioned limits are absorbed for 10 seconds before returning `HTTP 429` with an explicit `Retry-After` header.

## 4. RFC-044: Zero-Downtime Schema & Vector Index Migrations
All relational migrations follow expand-and-contract dual-write semantics with backward-compatible views during rollout windows. Vector store re-indexing uses blue/green collection aliases (`docs_v2`, `docs_v3`) so query traffic cuts over atomically only after document checksum parity and permission ground-truth verification succeed.

## 5. RFC-045: Automated Vault Secret Rotation
Static database passwords and third-party API keys are prohibited in Kubernetes manifests. HashiCorp Vault dynamically mints Postgres roles with a **7-day TTL** and triggers graceful connection-pool drains 12 hours prior to credential expiration.
