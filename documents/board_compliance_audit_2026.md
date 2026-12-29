# 2026 Board Compliance, Procurement & Open-Source Audit Report

**Document ID:** `board_compliance_audit_2026` | **Audience:** `team:legal`, `team:finance`, `team:executives`

## 1. Annual Procurement & External Contractor Audit
Finance and Legal audited all Q3 external consulting agreements. Total external **Q3 contractor spend reached 194 thousand dollars** across 6 security and product-design specialists. Contract extensions beyond 90 cumulative days now require written VP and Procurement sign-off prior to PO issuance.

## 2. Open-Source License & Dependency Audit (`OSS-2026-Q3`)
Automated SBOM scans across 142 production repositories flagged one transitive **`AGPL-3.0` dependency** inside an internal reporting prototype (`pdf_export_worker`). Engineering replaced the module with an Apache-2.0 library prior to commercial distribution, leaving zero copyleft license exposure in customer-facing builds.

## 3. ISO 27001 & GDPR Subprocessor Registry
- **ISO 27001 Surveillance Audit:** Passed with zero major non-conformities; two minor observations on vendor offboarding evidence retention were closed in October.
- **GDPR Subprocessor Registry:** Verified DPA coverage (`Clause CL-08.2` 24-hour breach notification SLA) across all EU-West hosting, logging, and observability subprocessors.

## 4. Litigation Hold & E-Discovery Readiness
Legal maintains an active litigation-hold preservation lock (`HOLD-2026-02`) on legacy billing migration Slack archives pending routine commercial dispute resolution. Retention policies automatically exempt active holds from 90-day Slack pruning.
