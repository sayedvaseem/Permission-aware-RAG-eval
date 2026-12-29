# Q3 Financial Performance, Platform Budget & Cloud Unit Economics

**Document ID:** `q3_platform_budget` | **Audience:** `team:finance`, `team:executives` | **Confidentiality:** Confidential

## 1. Q3 Platform Engineering Budget vs Actuals
The approved **Q3 platform team budget was 1.8 million dollars (`1,800,000 USD`)**, allocated across infrastructure compute (62%), observability tooling (18%), third-party data warehouses (12%), and contingency reserves (8%). Actual Q3 spending closed at **2.04 million dollars**, representing a **13.3% (240 thousand dollar) variance over plan**.

## 2. Root Cause of Cloud Spending Overrun
Cloud expenditure exceeded plan primarily due to unthrottled **large-scale load testing performed in August** ahead of the v2 API beta milestone. Auto-scaling GPU and vector indexing nodes remained provisioned across 72 hours of peak synthetic load benchmarks, adding 185 thousand dollars in spot/on-demand EC2 bills plus 55 thousand dollars in ephemeral data-warehouse query bursts.

## 3. Cloud Unit Economics & SaaS Gross Margin
Despite August's one-time testing spike, core production unit economics improved measurably following the **Graviton3 instance migration**:
- Unit compute cost fell from 0.44 dollars to **0.31 dollars per million API requests**.
- Blended **SaaS gross margin in Q3 held at 79.4 percent** after allocating 1.1 million dollars of cloud hosting and support engineering costs.

## 4. Major Vendor Invoices & Cash Runway
- **Snowflake (`INV-2026-0419`):** **285 thousand dollars** for 95,000 Business Critical compute credits (Net 30).
- **Datadog (`INV-2026-0912`):** **312 thousand dollars** annually covering 420 APM hosts and 18 TB log indexing.
- **Okta (`INV-2026-0603`):** **78 thousand dollars** for 350 workforce SSO seats.
- **Series B Runway:** Net monthly cash burn averaged **680 thousand dollars** in Q3, leaving **31 months of cash runway** at current hiring velocity.

## 5. Q4 Cost Controls
Effective October 1, ephemeral load-test clusters automatically terminate after **4 hours** (`TTL=4h`) via AWS EventBridge schedules, projected to save 160 thousand dollars per quarter.
