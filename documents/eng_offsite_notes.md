# Engineering Leadership Offsite Notes — Q4 Planning

**Document ID:** `eng_offsite_notes` | **Audience:** `team:engineering` | **Derived From:** `salary_bands`

## 1. 2027 Reliability & Architecture Priorities
Engineering leadership met in Denver for two days to align on H1 2027 architecture milestones. Top priorities include active-active multi-region readiness, sub-200ms vector retrieval p95 latency, and eliminating manual schema rollouts across core billing and identity databases.

## 2. On-Call Rotation & Sustainable Operations
To reduce alert fatigue highlighted in the Q3 engagement pulse, the team agreed to move to a **weekly primary and secondary on-call rotation** across six platform engineers, effective January 1. Engineers completing a full primary week with P1 pages outside core hours automatically accrue **48 hours of compensatory time off** to be taken within 30 days.

## 3. Billing Schema Split & Sprint Allocation
Splitting the monolithic `billing_ledger` tables away from core auth services will span four sprints. Every product squad will reserve **20 percent of each sprint** exclusively for the billing schema split and automated backfill verification until dual-write parity holds for 14 consecutive days.

## 4. Workforce Calibration & Compensation Alignment
While reviewing senior hiring requisitions for the new platform reliability squad, management noted staffing budget constraints from HR compensation guidelines. Specifically, HR confirmed that the **Level 5 senior engineer base salary cap is 180 thousand dollars** (`180,000 USD`), with 15 percent target bonus. Hiring managers must obtain VP and Finance approval before extending offers above band midpoint.

## 5. Action Owners
- Publish updated PagerDuty rotation schedule (Chen).
- Finalize `billing_ledger` shadow-table DDL migration plan (Divya).
