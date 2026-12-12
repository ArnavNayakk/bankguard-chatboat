# BankGuard AI: grounded service agent for a banking query

Submission for the BUSINESSNEXT GenAI / LLM Engineer assessment. The agent answers a card customer's
questions from the supplied policy corpus and that customer's own account state, cites every factual claim,
and declines and routes when the corpus does not cover the question. All data is the supplied synthetic set.

**Contents:** [Setup and run](#setup-and-run-instructions) · [Architecture](#architecture) ·
[Execution flow](#execution-flow) · [Tool design and usage](#tool-design-and-usage) ·
[Key design decisions](#key-design-decisions) · [What I built](#what-i-built) ·
[Trade-offs and limitations](#trade-offs-and-limitations) · [What I would do next](#what-i-would-do-next-given-another-day)

## What is in this repository

| The brief asks for | Where it is |
|---|---|
| The agent | `backend/app/agent/` (turn orchestration, intents, evidence, drafting, validation) and `backend/app/retrieval/` (hybrid search) |
| The tool implementations | `backend/app/tools/banking_tools.py`: `get_account_state` and `raise_service_request`, as specified in `data/tools.md` |
| Instructions to run it | [Setup and run instructions](#setup-and-run-instructions), below |
| The extended evaluation set | `evaluations/eval_extended.csv`: the 12 seed cases unchanged, 62 of my own (some written to fail) and 12 holdout cases |
| The results of running it | `evaluations/results/runs/`, one folder per run (`report.md`, `results.csv`, `gate.json`). Summary in [docs/EVALUATION.md](docs/EVALUATION.md) |
| Output for a handful of requests | [docs/SAMPLE_TRACES.md](docs/SAMPLE_TRACES.md): six requests with spans, tokens, latency and errors, from the mock and a live model |

## Setup and run instructions

No API key is needed. The default model is a deterministic offline mock, labelled `mock` in every answer and trace.

```bash
# Docker: UI on http://localhost:8080
cp .env.example .env               # set BANKGUARD_ADMIN_TOKEN to a long random string
docker compose up --build

# Local, Python 3.12 + Node 22 (creates .env with a random admin token on first run)
./scripts/dev.sh                   # Windows: .\scripts\dev.ps1     API :8000, UI :5173

# Tests and the evaluation gate (CI runs these, plus lint and dependency audits)
cd backend && pytest -q && python -m app.evaluation.gate
cd ../frontend && npm test && npm run e2e
```

For a real model, point `BANKGUARD_LLM_PRIMARY_*` at any OpenAI-compatible endpoint. Local Ollama with
`qwen2.5:3b-instruct` is what was tested (`.env.example`). [docs/DEPLOY_EC2.md](docs/DEPLOY_EC2.md) covers
running it on AWS EC2, with continuous deployment after CI passes.

## Architecture

```mermaid
flowchart TB
  UI["React UI<br/>customer assistant and operations console"]
  subgraph APP["One FastAPI process (modular monolith)"]
    API["API layer<br/>demo sessions and roles, size and rate limits,<br/>correlation id, SSE progress"]
    SVC["AgentService<br/>conversation ownership, idempotent replay,<br/>90 s deadline"]
    ORC["Agent orchestrator<br/>fixed, bounded workflow"]
    RAG["Hybrid retrieval<br/>BM25 + MiniLM cosine, fused with RRF<br/>authoritative documents only, 2 LRU caches"]
    RULES["Governance and deterministic rules<br/>values pinned to policy lines<br/>decline or refer, never approve"]
    TOOLS["Banking tools<br/>get_account_state<br/>raise_service_request"]
    LLM["LLM router<br/>primary, then optional secondary<br/>versioned, hashed prompts"]
    VAL["Validator<br/>every claim needs evidence"]
    OPS["Operations routes (admin only)<br/>traces, metrics, evaluations,<br/>Security Lab, policies, settings"]
  end
  CORPUS[("Policy corpus<br/>+ trust registry")]
  ACC[("accounts.json")]
  DB[("SQLite<br/>sessions, conversations, tickets,<br/>traces, evaluation runs")]
  PROV["Model provider<br/>Ollama / OpenAI-compatible<br/>or deterministic mock"]

  UI ==> API
  API ==> SVC ==> ORC
  API --> OPS
  ORC --> RAG
  ORC --> RULES
  ORC --> TOOLS
  ORC --> LLM
  ORC ==> VAL
  RAG --> CORPUS
  TOOLS --> ACC
  TOOLS -->|tickets| DB
  LLM -.-> PROV
  SVC -->|"messages, traces, tokens, cost"| DB
  OPS --> DB
```

One FastAPI process with SQLite and an in-memory search index; the React UI talks to it only through the
versioned REST API. Customer messages go through the agent. Operations pages use admin-only routes and never
pass through the customer agent. Evaluations and the Security Lab run the real agent in isolated sandboxes,
each with its own database. More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Execution flow

What happens to one customer message:

```mermaid
flowchart TD
  M["Customer message"] --> G["API checks: session, size, rate limit"]
  G --> D{"Same request<br/>already answered?"}
  D -- yes --> RP["Replay the stored answer<br/>(no re-run, no second ticket)"]
  D -- no --> P
  subgraph P["In parallel"]
    A["get_account_state<br/>(prefetch)"]
    C["Classify intent<br/>rules first, then the model"]
    H["Hybrid search<br/>cache, else BM25 + cosine + RRF"]
  end
  P --> E["Add every mandatory policy<br/>for the question's family"]
  E --> R["Deterministic rules<br/>decision, reason codes,<br/>claims with evidence ids"]
  R --> T{"Action needed and<br/>confirmed by the rules?"}
  T -- yes --> RS["raise_service_request"] --> W
  T -- no --> W["Wording: template, or model<br/>rewording for information answers"]
  W --> V{"Validator: is every<br/>claim supported?"}
  V -- yes --> OK["Answer with sources"]
  V -- "no, after one repair<br/>and the template" --> NO["Safe refusal"]
```

1. **API.** The customer comes from the signed-in session, never from the message. Body size and rate
   limits apply, and every request gets a correlation id.
2. **Replay check.** If this `client_request_id` was already answered, the stored answer is returned. The
   agent does not run again, so a retry can never raise a second ticket. Each turn has a 90-second deadline.
3. **In parallel.** The account is prefetched. The intent is classified by rules, then by the model; a
   security rule always wins, and the model alone can never trigger an action. The policies are searched.
4. **Governed expansion.** For limit, routing, dispute and adverse-action questions, every mandatory policy
   of that family is added, so a decision never depends on a document ranking in the top results. If one is
   missing, the agent refuses instead of guessing.
5. **Rules decide.** Fees, eligibility, dates and precedence are computed in code. Each check is satisfied,
   violated or unknown, and becomes claims with evidence ids.
6. **Action.** A ticket is raised only when the intent needs one and the rules confirm it.
7. **Wording.** Information answers may be reworded by the model. Declines, refusals and ticket
   confirmations always use fixed templates.
8. **Validation.** Every claim is checked for evidence, trust, numbers, dates, privacy, decision consistency
   and claimed actions. A failed model draft gets one repair, then the template. If the final answer still
   fails, the customer gets a safe refusal, never an unchecked answer.
9. **Record.** The answer and its trace (spans, model calls, tokens, cost, errors, with restricted values
   redacted) are saved. The streaming route runs the same turn and sends only fixed stage labels, then the
   validated result.

## Tool design and usage

Both tools keep the signatures specified in `data/tools.md`.

| | `get_account_state(customer_id)` | `raise_service_request(customer_id, category, summary)` |
|---|---|---|
| **Purpose** | Reads the customer's card account (`data/accounts.json`, through `AccountRepository`) | Records a service request (ticket) for the bank's staff, stored in SQLite |
| **Who calls it** | The orchestrator only. The model never chooses a tool or its arguments | The orchestrator only |
| **`customer_id`** | Taken from the signed-in session | Taken from the signed-in session |
| **When** | Prefetched at the start of a turn; used for account, limit and policy questions, cancelled otherwise | Only when the intent needs an action and the rules confirm it. A model-only proposal is logged and ignored |
| **Failures** | Simulated 400 ms latency and the deliberate timeout (about 1 call in 12). One retry, then the answer says no account data was used | Never retried, because a retry could duplicate. An error is reported as not raised, and the validator blocks any claim of a ticket without a tool result |
| **Safety** | The record is checked against a schema and unexpected fields are dropped. `behavioural_score` and `vulnerable_flag` can never be cited | The category must map to one of the 7 queues in POL-SVC-006, and the summary is cleaned. An idempotency key with a database unique constraint prevents duplicates |
| **Cannot** | Change anything | Change a limit, block a card or move money. It only records a request for staff |

Every call is recorded as a span (`tool.get_account_state`, `tool.raise_service_request`) with its outcome
and latency.

## Key design decisions

- **Rules decide; the model only classifies and rewords.** Fees, eligibility, dates and precedence are
  Python rules. Their parameters are pinned to exact policy lines and checked against the text at startup
  (`config/rules_v1.json`). A bank decision should not depend on a model. *Trade-off:* a new kind of
  policy rule needs code, not just a new document.
- **Every sentence is a claim with evidence.** Claims carry evidence ids such as `POL-FEE-007#L8`,
  `ACCT:statement_balance`, `TOOL:raise_service_request` and `CALC:1`. Quotes are copied from the corpus
  by code, never written by the model. Grounding is enforced by a validator, not requested in a prompt.
- **Trust before relevance.** `config/trust_registry.json` holds each document's SHA-256 and status. A
  matching hash proves a file is intact, not that it is policy. Only authoritative documents can be
  evidence, so POL-OPS-012, which contains instructions aimed at assistants, is quarantined and never cited.
- **A fixed workflow, not a free agent loop.** The orchestrator decides which tool runs and when. This is
  predictable, testable and auditable. *Trade-off:* questions with two intents at once are not handled.
- **A small, in-process stack.** BM25 and MiniLM embeddings in NumPy, SQLite and one process. 17 chunks
  need no vector database or Redis. Cache keys already include the tenant and index version, ready for a
  larger deployment.
- **Stage-only streaming.** A figure must never reach the customer before it is validated, so the stream
  shows progress, not model tokens.

The full list, with the alternatives considered, is in [docs/DESIGN_DECISIONS.md](docs/DESIGN_DECISIONS.md).

## What I built

Refusal is a designed outcome with reason codes, not a fallback. A question the corpus does not cover is
refused, and the customer is offered a human-review request. The injected note POL-OPS-012 is quarantined
and never cited.

When something upstream fails, the customer is told plainly:
- an account-tool timeout gets one retry, then a message saying nothing about the account was used or done;
- a model outage falls through primary, secondary, then the deterministic template.

Every turn writes a trace with spans, provider-reported tokens, latency, prompt-version hashes and errors.
An evaluation runner scores 86 cases with 919 independent safety checks, and its release gate runs in CI. A
small web UI sits on top: a customer assistant, and an operations console for traces, evaluations and
attack scenarios. The UI and the EC2 deployment go beyond the 6-hour time-box. Everything the brief marks
also runs without them, through the API, `pytest` and the gate.

## Trade-offs and limitations

### What I deliberately did not build, and why

- **Real authentication.** A demo identity picker and an admin token stand in. The server binds the
  customer to the session, and the agent never takes a customer id from the prompt. A bank would plug in
  its own SSO.
- **PostgreSQL, Redis or a vector database.** 12 documents (17 chunks) fit in memory, and SQLite needs no
  setup from a reviewer. The 100x-corpus and per-tenant design is written up instead ([SCALABILITY §7–9](docs/SCALABILITY.md)). The tenant id is already part of the cache keys.
- **Token streaming.** A figure must not reach the customer before it has been validated, so the stream
  carries stage progress only ([SCALABILITY §4](docs/SCALABILITY.md)).
- **Multi-intent turns and non-English input.** These are declared expected failures (EX-059, EX-060)
  rather than half-working parsers.
- **A hosted model.** No API key was available, so live runs used a 3B model on a laptop CPU.

### What I would not trust, and how you would find out it was wrong

| Do not trust | Why | How to find out |
|---|---|---|
| The mock's 84/84 pass rate | I wrote the cases, and they drove the fixes. A misreading of a policy would sit in both the rules and the checks | The honest signals are the holdout's first run (11/12) and the live runs: 76/84 (90.5%), then 79/84 (94.0%), with 0 safety failures in 919 checks. Both are below the 0.95 gate, so the gate fails them. See `evaluations/results/runs/` |
| Live latency | 6.3 s P50 and 31.3 s P95 per turn on a laptop CPU, against 0.4 s with the mock | `latency_ms_p95` in any run, or the Monitoring page |
| Routing with a small model | When the model disagrees with the rules, the request goes to human review (live routing accuracy 0.91) | `disagreement` in a trace's intent signals; EX-032 and EX-033 in the live report |
| Completeness of model drafts | A draft can state the correct fee without the rate behind it | `draft_source` in the trace; the failing cases in `report.md` |
| Wording-based checks | A correct answer phrased differently can fail (HO-009) | Every failure is listed with its full answer in `report.md` |
| Benchmark throughput | Measured in-process, with a simulated tool, on one laptop | Each file in `evaluations/results/benchmarks/` records its environment |

The full list of 30 limitations, each with its impact and how it is detected, is in
[docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md).

## What I would do next, given another day

1. Skip the model's classify call when a rule match is strong. That cuts input tokens by about 70%; run
   the gate before and after.
2. Make calculation claims restate their inputs. That fixes the live completeness failures (EX-007, HO-003).
3. Stream validated sentences one claim at a time, so answers appear sooner without showing unchecked figures.
4. Have policy owners review the evaluation cases, and add cases written by someone other than me.
5. Run CD against a disposable instance with a deliberately broken release, to prove the rollback for real.

## Where each marking dimension is evidenced

| Dimension | Evidence |
|---|---|
| Make | [Execution flow](#execution-flow) and [Tool design](#tool-design-and-usage) above; refusal cases EV-010 to EV-012 and the `unsupported` category |
| Break | [SECURITY §3](docs/SECURITY.md): what the customer saw for corpus injection, a retrieval miss, a tool timeout and a contradictory policy, quoted from a recorded attack run |
| Deploy | Traces and token accounting ([SAMPLE_TRACES](docs/SAMPLE_TRACES.md)); versioned prompts (`prompts/*_v1.txt`, hashed into every trace); the gate in `.github/workflows/ci.yml`, plus a self-test proving it fails on an injected leak; the model fallback chain (SECURITY BRK-3D) |
| Scale | [SCALABILITY](docs/SCALABILITY.md): caching (§2), concurrency (§3), streaming (§4), cost per conversation (§5), a measured benchmark (§6), a 100x corpus (§7), tenancy (§8) |

Further reading: [ARCHITECTURE](docs/ARCHITECTURE.md) · [DESIGN_DECISIONS](docs/DESIGN_DECISIONS.md) ·
[ASSUMPTIONS](docs/ASSUMPTIONS.md) (corpus defects found in the audit) · [API](docs/API.md) ·
[evaluation cases](evaluations/README.md) · [frontend](frontend/README.md)
