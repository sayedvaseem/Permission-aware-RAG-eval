# Spec: Webhooks v2 HMAC Signing Standard

## Summary
Every outbound webhook includes header `X-Acme-Signature-256` signed with HMAC-SHA256 and a 5-minute timestamp tolerance to prevent replay attacks.

## Customer Guidance
Sales engineers may share these technical limits with prospective enterprise accounts.
