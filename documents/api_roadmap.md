# Acme Cloud Product & Public API Roadmap (2026–2027)

**Document ID:** `api_roadmap` | **Audience:** `team:engineering`, `team:sales` | **Status:** Active

## 1. Public v2 REST & Streaming API Beta
The **v2 Public API beta opens on October 15, 2026** for Design Partner and Enterprise tier accounts. The v2 surface introduces idempotent ingestion endpoints, cursor-based audit exports, and native tenant permission metadata hooks.
- **Rate Limits for v2 API Beta:** Standard beta workspaces receive **1,200 requests per minute** burst capacity and **60 requests per second** sustained throughput per workspace key. Dedicated enterprise clusters may request up to 5,000 RPM through Solutions Engineering.

## 2. GraphQL v3 Federation & Bulk Export API
In Q1 2027, GraphQL v3 will unify Billing, Usage Analytics, and Audit Logs behind a single federated schema with persisted queries and depth limiting (`max_depth=6`) to prevent expensive nested joins.

For compliance teams pulling >1 million audit events, the **Async Bulk Export API** generates signed Parquet/JSONL bundles in S3/GCS with `24-hour` pre-signed URLs and SHA-256 manifest checksums.

## 3. Outbound Webhooks & SDK Retry Policy
Enterprise customers subscribing to `document.indexed` and `access.denied` events verify payloads using **`HMAC-SHA256` signatures** in the `X-Acme-Signature` header within a 5-minute replay tolerance window. Official Python and TypeScript SDKs enforce exponential backoff with full jitter across up to **4 retry attempts** for `429` and `503` responses.

## 4. Deprecation & Field Communication Guidelines
Account Executives may share v2 beta availability and published rate limits with qualified prospects under NDA. General availability pricing tiers remain governed by the Q4 Sales Playbook; v1 endpoints remain supported with security patches through **September 30, 2027**.
