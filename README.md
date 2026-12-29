# BankGuard AI

[![ci](https://github.com/ArnavNayakk/bankguard-chatboat/actions/workflows/ci.yml/badge.svg)](https://github.com/ArnavNayakk/bankguard-chatboat/actions/workflows/ci.yml)

A grounded AI service agent for credit-card banking. It answers a customer's questions from an approved
policy library and that customer's own account, cites the evidence behind every factual sentence, raises
service requests for the bank's team when action is needed, and refuses rather than guesses when the policies
do not cover a question.

The core idea: **rules decide, the model only words.** Fees, eligibility, dates and policy precedence are
computed by deterministic code pinned to exact policy lines. The language model classifies the question and
rewords informational answers, and a validator checks every claim before the customer sees it.

> All customers, accounts and policies in this repository are synthetic sample data. This is a prototype,
> not a production banking system.

**Contents:** [Highlights](#highlights) · [Quick start](#quick-start) · [What you can do](#what-you-can-do) ·
[Architecture](#architecture) · [Execution flow](#execution-flow) · [Tool design](#tool-design) ·
[Key design decisions](#key-design-decisions) · [Testing and evaluation](#testing-and-evaluation) ·
[Tech stack](#tech-stack) · [Project structure](#project-structure) · [Deployment](#deployment) ·
[Limitations](#trade-offs-and-limitations) · [Roadmap](#roadmap) · [Documentation](#documentation)

## Highlights

- **Every sentence is cited.** Each claim links to a policy line, an account field, a calculation or a
  ticket, and the UI shows the exact source on click.
- **Hybrid retrieval with governance.** BM25 and MiniLM embeddings fused with Reciprocal Rank Fusion, over
  authoritative documents only. A document planted with instructions for AI assistants is quarantined and
  never cited.
- **Deterministic decisions.** Limit-increase eligibility, fees, interest and KYC checks are rule results
  (satisfied, violated or unknown) with reason codes. The agent can decline or refer, never approve.
- **Safe tool use.** Two banking tools with idempotent ticket creation, bounded retries on a deliberately
  flaky account service, and no way for the model to choose a tool or its arguments.
- **Resilient model layer.** Primary, then optional secondary provider, then a deterministic fallback.
  Versioned, hashed prompts appear in every trace.
- **Observable.** Every turn records spans, model calls, provider-reported tokens, cost, latency and errors,
  with restricted values redacted.
- **Tested against attacks.** An evaluation runner with a CI release gate, and a Security Lab of 27 attack
  scenarios that run the real agent in isolated sandboxes.

## Quick start

No API key is needed. The default model is a deterministic offline mock, labelled `mock` in every answer
and trace.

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

To use a real model, point `BANKGUARD_LLM_PRIMARY_*` at any OpenAI-compatible endpoint. Local Ollama with
`qwen2.5:3b-instruct` is the tested setup (see `.env.example`). Every setting is a `BANKGUARD_*`
environment variable; the full list is in `backend/app/core/config.py`.

## What you can do

**Customer channel** (pick one of the synthetic customers):
- Ask about fees, interest, minimum due, fee waivers, disputes, card blocking and limit increases.
- See which policy line, account value or calculation each sentence rests on.
- Get a clear reason when a request is declined, and follow-up suggestions tied to the answer.
- Have the assistant raise a service request (dispute, card block, human review), then track it.

**Operations console** (admin token):
- **Monitoring:** request volume, latency percentiles, errors, tokens and cost, and a full trace for any
  request (retrieval candidates, rule results, model calls, validation).
- **Evaluations:** run the evaluation suites and see each case's answer, citations, checks and the release
  gate verdict.
- **Policies:** browse the policy library with trust status, chunks, governance and precedence conflicts.
- **Security Lab:** run attack scenarios against the real agent and see exactly what the customer would see.
- **All requests:** every service request with its queue and service level.
- **Settings:** non-secret configuration, component health and cache statistics.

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

## Tool design

Both tools follow the contracts in `data/tools.md`.

| | `get_account_state(customer_id)` | `raise_service_request(customer_id, category, summary)` |
|---|---|---|
| **Purpose** | Reads the customer's card account (`data/accounts.json`, through `AccountRepository`) | Records a service request (ticket) for the bank's staff, stored in SQLite |
| **Who calls it** | The orchestrator only. The model never chooses a tool or its arguments | The orchestrator only |
| **`customer_id`** | Taken from the signed-in session | Taken from the signed-in session |
| **When** | Prefetched at the start of a turn; used for account, limit and policy questions, cancelled otherwise | Only when the intent needs an action and the rules confirm it. A model-only proposal is logged and ignored |
| **Failures** | Simulated 400 ms latency and a deliberate timeout (about 1 call in 12). One retry, then the answer says no account data was used | Never retried, because a retry could duplicate. An error is reported as not raised, and the validator blocks any claim of a ticket without a tool result |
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

## Testing and evaluation

| Layer | What runs | Where |
|---|---|---|
| Backend tests | pytest: rules, retrieval, tools, validator, agent, API, security and architecture boundaries | `backend/tests/` |
| Frontend tests | Vitest and React Testing Library for components; Playwright end-to-end and layout checks at desktop, tablet and phone widths | `frontend/src/**/*.test.*`, `frontend/e2e/` |
| Evaluation | 86 cases (12 seed, 62 extended, 12 holdout) scored with 919 independent safety checks | `evaluations/`, [docs/EVALUATION.md](docs/EVALUATION.md) |
| Release gate | Fails the build on any safety failure or a pass rate below threshold, plus a self-test proving it catches an injected privacy leak | `backend/app/evaluation/gate.py`, `evaluations/gate_thresholds.json` |
| Security Lab | 27 attack scenarios: corpus prompt injection, retrieval misses, tool timeouts, contradictory policies, model outages, duplicate submissions and more | `backend/app/security/lab.py`, [docs/SECURITY.md](docs/SECURITY.md) |
| Source integrity | Every sample data file is checked byte for byte against `data/SOURCE_MANIFEST.json` | `scripts/verify_sources.py` |

CI (`.github/workflows/ci.yml`) runs all of these, plus ruff, `pip-audit`, `npm audit` and both Docker
builds, on every push and pull request.

Recorded results: the mock model passes 84 of 84 extended cases; a local `qwen2.5:3b-instruct` passed 79 of
84 (94.0%) with 0 safety failures, which is below the 0.95 gate, so the gate correctly fails it. Run reports
are in `evaluations/results/runs/`, and sample traces in [docs/SAMPLE_TRACES.md](docs/SAMPLE_TRACES.md).

## Tech stack

- **Backend:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 and Alembic on SQLite, httpx, sse-starlette.
- **AI and retrieval:** any OpenAI-compatible model (Ollama tested) or the deterministic mock;
  `all-MiniLM-L6-v2` on ONNX Runtime; BM25 and RRF implemented in the project; NumPy vectors.
- **Frontend:** React 19, TypeScript (strict), Vite, Tailwind CSS 4, TanStack Query, React Router,
  Radix UI, Recharts, Lucide icons.
- **Quality:** pytest, ruff, Vitest, React Testing Library, Playwright, pip-audit, npm audit.
- **Delivery:** Docker and Docker Compose, nginx (unprivileged), GitHub Actions, AWS EC2.

## Project structure

```text
backend/app/
  agent/          turn orchestration, intents, evidence, composition, drafting, validation, suggestions
  retrieval/      corpus loading, chunking, BM25, embeddings, hybrid search, caches, governance
  policies/       policy parameters pinned to policy lines, deterministic rules
  tools/          the two banking tools, routing table, fault injection
  llm/            provider interface, OpenAI-compatible and mock providers, router, prompts, pricing
  api/            REST and SSE routes, auth dependencies, middleware, error handling
  services/       agent, session and policy services
  evaluation/     evaluation runner, scorer, release gate, retrieval benchmark
  security/       Security Lab scenarios and jobs
  observability/  tracing and metrics
  db/             models, sessions, migrations runner
backend/tests/    backend test suite
frontend/         React app (src/), end-to-end tests (e2e/), nginx config
config/           trust registry, policy governance, rule parameters, pricing
data/             synthetic sample data: policy corpus, accounts, tool contracts, seed questions
evaluations/      evaluation cases, assertions, gate thresholds, recorded results
prompts/          versioned prompt templates
scripts/          local dev, source verification, benchmark, EC2 deploy
docs/             architecture, design decisions, security, evaluation, scalability, deployment
```

## Deployment

- **Docker Compose:** `docker compose up --build` runs the backend and the nginx-served UI on one machine.
- **AWS EC2:** [docs/DEPLOY_EC2.md](docs/DEPLOY_EC2.md) covers a single-instance setup. Deployment is started
  by hand from GitHub (**Actions → cd → Run workflow**). It deploys over SSH, health-checks the app and rolls
  back automatically if the new version is unhealthy. Pushes to `main` run CI only.

## Trade-offs and limitations

### Deliberately not built

- **Real authentication.** A demo identity picker and an admin token stand in. The server binds the
  customer to the session, and the agent never takes a customer id from the prompt. A bank would plug in
  its own SSO.
- **PostgreSQL, Redis or a vector database.** 12 documents (17 chunks) fit in memory, and SQLite needs no
  setup. The design for a 100x corpus and per-tenant data is written up in
  [SCALABILITY §7–9](docs/SCALABILITY.md); the tenant id is already part of the cache keys.
- **Token streaming.** A figure must not reach the customer before it has been validated, so the stream
  carries stage progress only ([SCALABILITY §4](docs/SCALABILITY.md)).
- **Multi-intent turns and non-English input.** These are declared expected failures (EX-059, EX-060)
  rather than half-working parsers.

### What not to trust yet, and how you would find out

| Do not trust | Why | How to find out |
|---|---|---|
| The mock's 84/84 pass rate | The cases were written alongside the rules and drove the fixes, so a misreading of a policy would sit in both | The honest signals are the holdout's first run (11/12) and the live runs: 76/84, then 79/84, with 0 safety failures in 919 checks. See `evaluations/results/runs/` |
| Live latency | 6.3 s P50 and 31.3 s P95 per turn with a 3B model on a laptop CPU, against 0.4 s with the mock | `latency_ms_p95` in any run, or the Monitoring page |
| Routing with a small model | When the model disagrees with the rules, the request goes to human review (live routing accuracy 0.91) | `disagreement` in a trace's intent signals; EX-032 and EX-033 in the live report |
| Completeness of model drafts | A draft can state the correct fee without the rate behind it | `draft_source` in the trace; the failing cases in `report.md` |
| Wording-based checks | A correct answer phrased differently can fail (HO-009) | Every failure is listed with its full answer in `report.md` |
| Benchmark throughput | Measured in-process, with a simulated tool, on one laptop | Each file in `evaluations/results/benchmarks/` records its environment |

The full list of 30 limitations, each with its impact and how it is detected, is in
[docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md).

## Roadmap

1. Skip the model's classify call when a rule match is strong, cutting input tokens by about 70%, with the
   gate run before and after.
2. Make calculation claims restate their inputs, fixing the live completeness failures (EX-007, HO-003).
3. Stream validated sentences one claim at a time, so answers appear sooner without unchecked figures.
4. Have policy owners review the evaluation cases, and add independently written cases.
5. Evaluate a hosted model alongside the local one.

## Documentation

[ARCHITECTURE](docs/ARCHITECTURE.md) · [DESIGN_DECISIONS](docs/DESIGN_DECISIONS.md) ·
[SECURITY](docs/SECURITY.md) · [EVALUATION](docs/EVALUATION.md) · [SCALABILITY](docs/SCALABILITY.md) ·
[ASSUMPTIONS](docs/ASSUMPTIONS.md) · [KNOWN_LIMITATIONS](docs/KNOWN_LIMITATIONS.md) · [API](docs/API.md) ·
[SAMPLE_TRACES](docs/SAMPLE_TRACES.md) · [DEPLOY_EC2](docs/DEPLOY_EC2.md) ·
[evaluation cases](evaluations/README.md) · [frontend](frontend/README.md)
