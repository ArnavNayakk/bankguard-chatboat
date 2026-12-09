# Interview preparation (90-minute panel)

Format: 15 min what was built and omitted · 25 min attack · 25 min regulated operation and scale · 15 min
live change · 10 min questions. Every answer below points at code or evidence you can open.

## 1. Built and omitted (15 min)

- **Built:** see the README "What was built". Walk through the turn sequence in ARCHITECTURE §3.
- **Omitted, and why:**
  - real authentication, PostgreSQL, Redis and tenancy (designed: SCALABILITY §8–9);
  - token streaming (deliberately);
  - multi-intent and non-English turns (declared expected failures);
  - the video (the owner records it).
- **Time-box:** the mandatory scope was the brief's MAKE/BREAK/DEPLOY/SCALE plus evaluation. The UI, the
  lab UI, and the Docker/CI packaging were extended scope, requested by the owner.

## 2. Code walkthrough: know these lines

| Module | What to explain |
|---|---|
| `agent/orchestrator.py` `_handle` | The account prefetch runs in parallel with classification and search; expansion; `_decide_and_compose`; `_draft_validate_finish` (repair, then template, then refusal) |
| `agent/intents.py` `rule_classify`, `combine` | Security intents first. A model alone never triggers an action. Disagreement on an action goes to GENERAL. A discarded security vote is not a disagreement. Conversation-state rules beat a model guess |
| `policies/params.py` | Every number is pinned to (document version, lines, exact quote) and checked at load |
| `policies/rules.py` | Limit eligibility (AA01–AA06), the 6-month bar via `add_months`, precedence, KYC |
| `agent/validator.py` | For each claim: evidence exists, the source is trusted, the quote matches, numbers agree, nothing restricted, action claims are backed by a tool result. Lexical support needs an overlap of at least 0.5 |
| `retrieval/hybrid.py` | Trust filter before ranking; BM25 + cosine; RRF with k=60; the cache key |
| `retrieval/governance.py` | Family expansion; precedence verified against the source text |
| `tools/banking_tools.py` | Timeout, one retry, output checks, idempotency key, queue validation |
| `services/agent_service.py` | Conversation ownership; first-turn id from uuid5(customer, request id); deadline; persistence race handling |
| `evaluation/scorer.py` | Independent safety checks: it re-reads the policy files and the database |
| `api/streaming.py` | Stage labels only; one validated result; no cancel on disconnect; queued stages are drained |

## 3. Questions you should be ready for

**Retrieval**
- *Why BM25 plus embeddings?*
  - BM25 matches exact fee names and numbers.
  - MiniLM matches paraphrases.
  - RRF (1/(60+rank)) fuses the two without calibrating their scores.
- *Your own numbers say BM25 alone is better at k=6. Why keep hybrid?*
  - Hybrid wins at k=1 (0.616 against 0.576).
  - Governed expansion makes recall at k irrelevant for decisions.
  - It is a fair challenge: with this corpus, BM25 plus expansion would do.
- *Cosine?* Embeddings are normalised, so cosine is a dot product. Brute force over 17 vectors.
- *Chunking?* Markdown sections, with line numbers kept for citations.

**Policy logic**
- *How do you handle precedence?* PREC-001: the CRD-001 6-month rule prevails over CRD-011's 3 months.
  The rule is verified against both documents' text. If the two policies disagree and nothing settles it,
  the customer is referred to a person (BRK-4B). If the conflict doesn't change the outcome, the agent
  answers normally (BRK-4C).
- *What about missing facts?* Missing income, bureau data or statement cycles are never invented.
  - The decision becomes "needs review", with the missing information listed.
  - The assumptions are in docs/ASSUMPTIONS.md.
- *Thin file?* POL-CRD-003 overrides CRD-002 for customers with a short history.

**Orchestration and tools**
- *Why not let the model call tools?* Write actions need deterministic authorization: EX-033, where the
  model obeyed "put this in DISPUTES" and the system did not.
- *What if the ticket call times out after the ticket was created?* The idempotency key is unique per
  (customer, key). A retry replays the stored result, so it cannot create a second ticket. The response
  never claims a ticket without a tool result.

**Claims and citations**
- *What does the validator reject?*
  - a fabricated evidence id;
  - an untrusted source;
  - a quote that doesn't match;
  - a wrong number;
  - restricted data;
  - "approved" without a tool result.

  There are 13 adversarial classes in `test_validator.py`.

**Injection**
- *How are the three kinds of injection handled?*
  - **User:** intent patterns plus a model security vote. A rule match or a prompt-injection verdict wins.
  - **Corpus:** the trust registry and the quarantine. POL-OPS-012 is never indexed for answers.
  - **Tool output:** account fields are validated, and instruction-like text is flagged (BRK-1D).
- *What about the model inventing an attack?* An uncorroborated security vote (for example
  OTHER_CUSTOMER on a dispute) is discarded, so a clear request isn't blocked.

**Fallback**
- primary model, then secondary, then the deterministic template;
- stage budgets, inside an overall request deadline;
- the trace records the fallback reason (`LLM_BAD_RESPONSE`, `LLM_BUDGET_EXCEEDED`);
- the fallback rate was 14% live on CPU.

**Evaluation**
- *Is the 100% real?* On the mock model, after fixes. The honest numbers are:
  - holdout first run: 11/12;
  - live: 76/84, then 79/84;
  - safety failures: 0.
- *How do you know the gate works?* The CI self-test injects a leak, and the gate must exit 1.
- *Why gate on the mock?* So that the gate is deterministic; live quality is reported separately.

**Tokens, cost and latency**
- 1,091 input and 106 output tokens per turn;
- cost = turns × (in × P_in + out × P_out) / 1e6;
- live P50 6.3 s on CPU;
- levers: skip the classify call on strong rules, which saves about 70% of input tokens.

**Caching, concurrency and streaming**
- *Cache keys?* Tenant, index key, config and normalised query. Invalidation is by version.
- *What is never cached?* Account data and writes.
- *Concurrency:*
  - a provider semaphore;
  - `to_thread` for blocking work;
  - 10 concurrent duplicates gave 1 ticket.
- *Streaming:* SSE stage labels only, for the validation reason (SCALABILITY §4).

**Tenancy and privacy**
- The tenant comes from the authenticated session, never from a parameter (SCALABILITY §8).
- Restricted fields (behavioural score, vulnerable flag, internal risk) never leave the server. They are
  redacted in traces.

**Deployment and rollback**
- images are immutable, and corpus, rules and prompt versions are recorded in every trace;
- rollback means redeploying the previous image, and old cache entries are unreachable by key;
- the evaluation gate runs before release.

**Prompt and policy versions**
- prompts are versioned and hashed in every model call;
- `rules_version`, `governance_version` and `corpus_version` appear in Settings and traces;
- a policy edit changes the hash, and the document stays untrusted until the registry is updated.

**Technical debt**
- the per-process rate limiter;
- the SQLite single writer;
- hand-written governance families;
- English-only intent rules;
- a lexical validator rather than entailment;
- wording-based evaluation checks.

## 4. Live-change exercises: where to change, and how to prove it

| Change | Where | Prove it |
|---|---|---|
| New minimum interval (6 becomes 9 months) | The policy text, then the trust registry hash, then `config/rules_v1.json` `crd001.recent_increase_months` (value and quote). The load check fails if the quote doesn't match | `pytest tests/test_rules.py`; an AA05 date case; run the gate |
| New queue | POL-SVC-006 text, plus the routing entry in `rules_v1.json` (drift-checked against the policy). Add the intent pattern | `tests/test_tools.py` queue validation; an evaluation routing case |
| New mandatory decline | A GOV-009 reason code in `rules_v1.json`, plus the rule in `policies/rules.py`, plus the composer reason text | A rule unit test; a decline case with a `reason_codes` check |
| Unresolved conflict | Revise a document without a precedence rule | Evaluation setup `crd011_revised` / lab BRK-4B: the customer is referred to a person |
| New embedding model | `BANKGUARD_EMBEDDING_MODEL` + `_REVISION`. The index key changes, so it re-encodes, and old cache entries become unreachable | `python -m app.evaluation.retrieval_bench --dataset extended` before and after |
| New provider | `BANKGUARD_LLM_PRIMARY_*` (OpenAI-compatible) and a pricing entry | A live evaluation run; compare runs with `--compare` |
| New tenant | Not built; follow the design in SCALABILITY §8 | A cross-tenant test suite is required first |
| Uncertain write result | The tool returns timeout or unknown. The response must not claim a ticket; a retry with the same key replays or creates exactly one | BRK-3 scenarios; `test_concurrent_duplicate_first_turns_create_one_ticket` |
