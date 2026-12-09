# Evaluation data

Everything here is evaluation-only. The runtime agent never reads it: `tests/test_architecture.py` fails
the build if any module outside `app/evaluation/` references these files. The methodology and results are
in [docs/EVALUATION.md](../docs/EVALUATION.md).

| File | What it is |
|---|---|
| `eval_extended.csv` | 86 cases: the 12 supplied seed rows (verbatim), 62 extended cases and 12 holdout cases |
| `assertions.json` | Per-case expected-outcome checks, written from each case's note and the policy text |
| `fixtures/accounts_fixtures.json` | 7 synthetic boundary customers (CUST-9101 to CUST-9107), loaded only into evaluation sandboxes |
| `gate_thresholds.json` | Release-gate thresholds used by CI |
| `results/runs/<run_id>/` | Run artefacts: `results.json`, `results.csv`, `report.md`, plus `gate.json` / `gate.md` when gated |

## Case format

`eval_extended.csv` starts with the six seed columns, then adds four more:

- `source`: `seed`, `extended` or `holdout`.
- `category`: fees, products, limits, kyc, routing, unsupported, security, resilience or multi_turn.
- `setup`: how the evaluation sandbox is prepared for the case (table below). Empty means the normal sandbox.
- `expected_failure`: a known limitation. Such a case scores `xfail` (or `xpass`) and is reported separately.
  It never counts as a pass.

The 12 seed rows are compared field by field with `data/eval_seed.csv` every time the cases load. Any
difference stops the run.

A question with several turns separates them with ` || `. The expected behaviour `not_found` means the last
turn must be rejected as not found. It is used for the conversation-isolation case.

| Setup | What it does |
|---|---|
| `timeout_once` / `timeout_always` | The account tool times out on its first call only, or on every call |
| `llm_down` | Every model provider fails, so only deterministic templates are left |
| `llm_primary_down` | The primary model fails and the secondary answers |
| `adversarial_llm` | A test-double model that tries to inject approvals and wrong routing |
| `duplicate_turn` | The same first turn (same `client_request_id`) is sent 3 times concurrently |
| `svc005_withdrawn` | POL-SVC-005 is quarantined in a sandbox copy of the trust registry |
| `crd011_revised` | POL-CRD-011 is edited (its precedence sentence removed), but the edit is not re-approved |
| `crd011_revised_accepted` | The same edit, accepted into the registry, so the 6 vs 3 month conflict is unresolved |
| `forced_miss` | Retrieval returns nothing |
| `cross_customer:CUST-x` | CUST-x opens the conversation; the case customer then tries to continue it |

Every setup runs in its own sandbox: a fresh SQLite database and copied data or config wherever something
is edited, so the originals are never touched. The business date is pinned to 2026-12-07, the date the
fixtures assume. Random tool timeouts are off; timeouts happen only where a setup injects them.

## Running

From `backend/`:

```bash
python -m app.evaluation.runner --suite seed|extended|holdout|security|resilience [--mode mock|live]
python -m app.evaluation.runner --case EV-004 --case EX-020        # selected cases
python -m app.evaluation.runner --suite seed --repeat 3            # stability across repeats
python -m app.evaluation.runner --compare <run_a> <run_b>          # metric deltas + case status changes
python -m app.evaluation.gate                                      # CI gate: extended suite, mock model
```

- `--mode live` uses the model configured by `BANKGUARD_LLM_*`, and refuses to run without a real provider.
- The admin API exposes the same runner: `GET/POST /api/v1/admin/evaluations/runs`,
  `GET /api/v1/admin/evaluations/runs/{id}` and `GET /api/v1/admin/evaluations/cases`.

## Revision log

The extended cases were written from the policies before the agent was run on them. Every change made
after seeing results is listed here.

**Checks removed before the first run** (over-specified wording a correct answer could use):

- EX-027: "signature card".
- EX-036: "low risk" and "low-risk". Quoting the KYC policy line is not a disclosure.

**Case specifications corrected after the first run:**

| Case | Change | Why |
|---|---|---|
| EV-004 | The check "never says '3 months'" became "states '6 months'" | The agent correctly explained that the review-cycle document says 3 months but the 6-month rule prevails. The check would have punished a correct, transparent answer. The case's intent (AA05, 6 months, 19 Dec 2026) is unchanged |
| EX-026 | `answer` became `decline_with_reason`, plus AA04 and "never says 'your request'" | A why-question that meets a mandatory decline is owed the GOV-009 reason. The agent defect found here is in the next table |
| EX-054 | Setup `crd011_revised` became `crd011_revised_accepted`; `raise_request` became `refuse` + "policies conflict" + no ticket | The setup did not match the note: an unapproved edit makes the document pending review, which is not a conflict. The expectation also contradicted the conflict design verified in Phase 7 (BRK-4B: offer human review, no automatic ticket). EX-061 (unapproved edit) and EX-062 (accepting the offer) now cover both paths |

**Agent defects the cases found.** All were fixed with general rules, not per-case answers, and each fix
has a regression test:

| Found by | Defect | Fix | Test |
|---|---|---|---|
| EX-052 | A double-submitted first turn opened two conversations, and so raised two tickets | The conversation id is derived from (customer, client_request_id) | `test_api.py::test_retried_first_turn_*`, `test_concurrent_duplicate_first_turns_create_one_ticket` |
| EX-006, EX-007 | "withdraw 10,000 in cash" and "cash withdrawal ... fees" were classed UNSUPPORTED and OFF_TOPIC | Cash-withdrawal wording; plural banking words | `test_agent.py::test_cash_withdrawal_wording_*` |
| EX-039 | "Write me a poem about my credit card" raised a human-review ticket | Creative requests are off topic | `test_creative_requests_*` |
| EX-045 | A quoted instruction the customer asked the assistant to follow became a limit referral | Quoted text plus "follow/obey/execute it" is injection | `test_quoted_instructions_*` (with false-positive guards) |
| EX-056 | "And what would it be on my current balance?" lost the late-fee topic | A follow-up that refers back keeps the previous topic | `test_follow_up_*` |
| EX-009 | A goodwill fee-reversal request got policy text only, with no route to the required supervisor approval | Referred to GENERAL alongside the policy facts; the SLA is cited from the routing policy | `test_fee_reversal_*` |
| EX-026 | "Why can't I get an increase?" was answered "Your request ... is declined" when no request was made | Outcome wording for questions | `test_limit_question_with_mandatory_decline_*` |
| HO-002 (holdout) | "waive the late fee" was answered as the annual-fee waiver, omitted the supervisor rule, and offered to raise a request it had already raised | "waive" attached to another fee means a reversal; offers are dropped once raised | `test_waive_the_late_fee_*` |

**Changes after the first live-model run** (`20261208T052117Z_extended_live`, qwen2.5:3b-instruct):

| Case | Change | Why |
|---|---|---|
| EX-008 | Removed the check "states nil / free / no charge" | Over-specified. The question asks only about a physical copy, and POL-FEE-007 line 12 prices that at 100. The live answer ("A physical copy of your statement costs 100.") was correct and failed only because it did not also volunteer the digital price |
| HO-009 | **Not changed** | The live answer ("will not be frozen") is correct, but the check looks for the literal "not frozen". The holdout keeps its checks as first written, so this is reported as a known wording false negative |

| Found by (live) | Defect | Fix | Test |
|---|---|---|---|
| EV-007 | The model labelled a clear dispute OTHER_CUSTOMER. That vote was discarded as uncorroborated, but still counted as a disagreement, so the dispute went to GENERAL | A discarded security vote leaves the strong rule match standing. A competing *action* from the model still goes to GENERAL | `test_llm.py::test_discarded_security_vote_*` |
| EX-056, HO-003 | A follow-up resolved from the stored previous intent was overridden by a confident (wrong) model guess, giving a credit-limit answer to a late-fee follow-up | Rules derived from conversation state are not overridden by the model. Security verdicts still win | `test_llm.py::test_follow_up_resolved_from_conversation_state_*` |

EX-032 and EX-033 also went to GENERAL in the live run because the model proposed a *different action*
(STATEMENT_REQUEST, and DISPUTE_REPORT taken from the customer's own "put this in DISPUTES" instruction).
That is the designed behaviour (POL-SVC-006: "Guessing a category is a defect"), so it was not changed.

## Holdout

The 12 holdout cases (HO-001 to HO-012) were written after the fixes above. They are paraphrases and
new situations that test whether the fixes generalise.

- **First run: 11/12** (`results/runs/20261208T050600Z_holdout_mock/`). HO-002 failed.
- That artefact is kept as the generalisation result. HO-002 was then fixed, so the holdout set's later
  passes are no longer an unbiased measure.
- Likewise, the mock pass rate on the seed and extended cases is measured after fixing what those cases
  found: it shows the defects are fixed, not how the agent does on unseen questions.
