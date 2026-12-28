# Spec: Official SDK Retry and Idempotency Policy

## Summary
Official Python and TypeScript SDKs retry HTTP 429 and 503 responses up to 4 times with an initial 250ms backoff and full jitter.

## Customer Guidance
Sales engineers may share these technical limits with prospective enterprise accounts.
