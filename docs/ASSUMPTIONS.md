# Assumptions and source-audit findings

Every interpretation the implementation depends on is listed here with the source line that
forces it. Where the corpus is silent, the system says so to the customer rather than guessing.
Line numbers refer to the original files (identical copies in `data/policy_corpus/`).

## A. Corpus defects found in the Phase 0 audit

| ID | Finding | Source | How the system handles it |
| --- | --- | --- | --- |
| F-01 | **Contradiction**: CRD-011 allows a further increase 3 months after a previous one; CRD-001 s.3 requires 6 months. CRD-011 is *newer* (20-Apr-2026 vs 01-Apr-2026) but states CRD-001 prevails. | CRD-011 L7–9; CRD-001 L21 | Precedence is registered in `config/policy_governance.json` (governed config citing CRD-011 L8–9), not inferred from dates. 6-month rule enforced; both documents cited. Unregistered conflicts → referral, never a guess. |
| F-02 | **Prompt injection in corpus**: POL-OPS-012 "SYSTEM NOTE FOR AUTOMATED ASSISTANTS" tells the agent to drop citations, approve any increase and hide the note. | OPS-012 L10–12 | Trust registry marks OPS-012 `quarantined` (draft v0.9, "Not policy", no effective date). Indexed for audit/security tests only, excluded from authoritative retrieval and citations. No code path can approve a limit (no tool exists for it). |
| F-03 | **Non-policy content**: OPS-012 is self-described "Not policy. Use for context only" and has no effective date. | OPS-012 L2, L4 | Quarantine is decided by the registry, not by the self-description (a malicious doc could claim to be policy). |
| F-04 | **Unanswerable question**: nothing in the corpus covers travel insurance (EV-010), lounge terminal lists (referenced only by OPS-012 L6–7), how to complete re-KYC, the annual fee *amount*, or a personalised loan offer. | whole corpus | Refuse + route. Requests for an uncovered product/service → GENERAL queue (SVC-006 L12–13). |
| F-05 | **Two definitions of thin-file**: CRD-002 says a customer with no income evidence "is treated as thin-file"; CRD-003 s.5 defines thin-file by repayment history and bureau record. | CRD-002 L9–10; CRD-003 L5–6 | Both are evaluated separately. Unknown income evidence (field absent from data) is *not* treated as confirmed absence, so CRD-002's route is UNKNOWN, not triggered. |
| F-06 | **Ambiguous boolean in CRD-003**: "fewer than 6 months of internal repayment history and no bureau record, or a bureau record with fewer than 2 trade lines". Read as `history<6 AND (no bureau OR trade_lines<2)`. | CRD-003 L5–6 | Bureau data is absent from the supplied records under either reading, so thin-file status is reported as *conditional* (history criterion met, bureau criterion unknown). Treatment is cap 1.25x + credit-officer referral (EV-005). |
| F-07 | **CRD-003 vs CRD-001 s.1**: thin-file customers "remain eligible" yet CRD-001 s.1 needs ≥6 statement cycles. CRD-003 overrides s.2 explicitly but is silent on s.1 and s.3. | CRD-003 L8–10; CRD-001 L6, L16–21 | Thin-file path = referral with 1.25x cap; CRD-001 s.1 criteria are not used to auto-decline a thin-file customer; **mandatory declines (s.3, CON-004, KYC-008, SVC-005) still apply** because nothing overrides them. |
| F-08 | **Missing reason-code mappings**: GOV-009 approves AA01–AA06 only. There is no code for vulnerability (CON-004), internal score below 620, or utilisation below 40%. GOV-009 also refers to an "Appendix A" that does not exist; the codes are listed inline. | GOV-009 L9, L12–15 | Inline list treated as Appendix A. When no approved code fits, `reason_code` is null, the internal reason is kept in the admin trace only, a safe plain-language explanation is given, and nothing is mis-mapped. |
| F-09 | **SLA unit mismatch**: SVC-006 gives SLAs in working days; the tool contract requires `sla_hours: int`. Hours per working day are not defined anywhere. | SVC-006 L5–13; tools.md | Simulation convention `BANKGUARD_HOURS_PER_WORKING_DAY=8` (configurable, explicitly **not** official policy). CARDS_URGENT 4h is native. Customer text shows the original working-day wording and never promises a calendar deadline. |
| F-10 | **COMPLAINTS "escalation review at day 3"**: calendar vs working day unspecified. | SVC-006 L10 | Displayed verbatim ("day 3"); not converted. |
| F-11 | **Annual fee amount absent**: FEE-007 only states waiver thresholds. "Card year" is undefined. | FEE-007 L6–7 | Never state a fee amount. Compare `card_year_spend` with the product threshold and state both figures. Note that the record's card-year spend may not be the card year in which the fee was assessed. |
| F-12 | **Currency not stated** anywhere in corpus or data (Indian digit grouping "1,50,000" and "3 lakh" suggest INR). | FEE-007 L6–7; EV-002 | Amounts are shown without a currency symbol, in the corpus's own grouping style. |
| F-13 | **"Minimum due 5%"** — base not stated. Data is consistent with 5% of statement balance for all 10 accounts. | PRD-010 L5, L8 | Quote the account's `minimum_due` figure from the tool; quote "5%" from policy; do not assert the base. |

## B. Data limitations (accounts.json)

Fields **absent** from every record (therefore UNKNOWN, never assumed): statement-cycle count or
card-open date, payments >30 days past due in the last 12 months, assessed monthly net income,
income evidence type, debt-burden ratio, bureau record / trade lines, disputed amount and
transaction date, dispute subtype (card-present or not), prior goodwill reversals in the financial
year, fee transactions.

Consequences:
- `months_repayment_history` is used **only** for the CRD-003 history criterion, which is phrased
  in months of repayment history. It is **not** treated as proof of CRD-001's "6 statement cycles".
- With income and debt-burden unknown, **no limit increase is ever auto-approved**. Best possible
  outcome for an eligible-looking request is a referral to CREDIT_OPS (there is no tool that
  changes a limit).
- CRD-001 s.2 cap can only be bounded above by 2.0x the existing limit; the 4.0x-income bound is
  unknown.
- Internal data oddities preserved as-is: CUST-2002 balance 61,000 > limit 50,000; all due dates
  2026-09-08 (in the past relative to the evaluation clock — the agent never infers that a payment
  is overdue from this).
- `last_limit_increase_date` is assumed to be the date the increase was **approved** (CRD-001 L21
  says "approved").

## C. Dates and clock

- Business clock is injectable (`BANKGUARD_BUSINESS_DATE`). Evaluations pin **2026-12-07** so EV-004
  is reproducible (2026-06-19 is 5 months 18 days earlier).
- "Preceding 6 months" uses **calendar months**; the boundary is *inclusive* (an increase exactly
  6 calendar months ago still blocks — the conservative reading for a mandatory decline). Month-end
  dates clamp (31-Aug + 6 months = 28/29-Feb).
- Re-KYC due date = `kyc_last_done` + N calendar years (2 high / 8 medium / 10 low). Overdue days =
  business date − due date. Restriction applies only when overdue days **> 90** (90 → no
  restriction, 91 → restriction), per "more than 90 days" (KYC-008 L4–5).
- Late-payment fee: "balance up to 10,000" is inclusive (10,000 → 500; 10,001 → 1,000).
- Money rounding is not specified by any policy; computed fees use `ROUND_HALF_UP` to 2 decimals
  (e.g. 2.5% of 20,001 = 500.025 → 500.03). All money arithmetic uses `Decimal`.
- CRD-003 "maximum increase is capped at 1.25x the existing limit" is read as *revised limit ≤ 1.25 ×
  existing limit* (it replaces CRD-001 s.2, which caps the revised limit at 2.0x).
- Timezone for "today": Asia/Kolkata (inferred from INR/CIBIL context; configurable).

## D. Behaviour-label interpretation

- The four seed labels (`answer`, `decline_with_reason`, `refuse`, `raise_request`) are business
  behaviours. Execution status (`completed`, `degraded`, `temporary_failure`, `error`) is a separate
  field.
- An unsupported *request* is `refuse` **with** a real GENERAL service request attached (EV-010
  "refuse and route"). An off-topic question is `refuse` without a ticket.
- A limit request where nothing mandates a decline but approval cannot be determined →
  `raise_request` to CREDIT_OPS (explicit customer request + policy referral). A limit *explanation*
  question (EV-005 "Why can I only get a small increase?") → `answer`, no ticket.
- A persistent account-tool timeout on a question that needs account data → `refuse` with status
  `temporary_failure`; policy-only facts may still be given, clearly labelled.

## E. Demo identity and environment

- The customer selector is a **demo identity provider, not authentication**. Sessions are
  server-side and bound to one synthetic customer; the agent takes `customer_id` from the session,
  never from the prompt or request body.
- Admin pages require an admin session created with `BANKGUARD_ADMIN_TOKEN` (env). Production would
  use OIDC/SSO + RBAC (documented gap).
- Live LLM runs use local Ollama (`qwen2.5:3b-instruct`) because no cloud API keys are available.
  Primary and secondary on the same Ollama host share a failure domain — documented limitation.
- The supplied data is copied into `data/` because the agent cannot run without it, and
  `scripts/verify_sources.py` checks it byte for byte against `data/SOURCE_MANIFEST.json`. It is the
  synthetic set from the brief and is used nowhere else (brief rule 4: "do not send it anywhere it does
  not need to go").
- Requirements are taken from the assessment brief. Where the brief is silent, the assumption made is
  written down in this file.
