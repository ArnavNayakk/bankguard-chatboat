# Architecture

A modular monolith: one FastAPI process with clear internal layers, SQLite for state, an in-memory search
index, and a React UI talking to it only through the versioned REST API.

## 1. Context

```mermaid
flowchart LR
  C[Customer browser] -->|HTTPS /api/v1, session token| UI[React UI / nginx]
  A[Ops admin browser] -->|admin session| UI
  UI -->|proxy| API[BankGuard API<br/>FastAPI]
  API --> DB[(SQLite<br/>sessions, conversations,<br/>tickets, traces, eval runs)]
  API --> IDX[(Policy index<br/>BM25 + vectors in memory,<br/>vectors cached on disk)]
  API -->|OpenAI-compatible HTTP| LLM[Model provider<br/>mock / Ollama / hosted]
  API --> T1[get_account_state<br/>simulated core banking]
  API --> T2[raise_service_request<br/>simulated ticketing]
  P[data/policy_corpus + config/trust_registry.json] -->|load + verify hashes| IDX
```

## 2. Components (`backend/app/`)

| Layer | Modules | Responsibility |
|---|---|---|
| API | `api/customer.py`, `admin.py`, `streaming.py`, `middleware.py`, `errors.py` | Versioned routes, sessions and roles, size limit, rate limit, correlation id, error envelope (no stack traces) |
| Services | `services/agent_service.py`, `session_service.py`, `policy_service.py` | Turn lifecycle: conversation ownership, idempotency, deadline, persistence |
| Agent | `agent/orchestrator.py`, `intents.py`, `evidence.py`, `composer.py`, `drafting.py`, `validator.py`, `tool_executor.py` | The bounded workflow in §3 |
| Policy rules | `policies/params.py`, `policies/rules.py` | Deterministic eligibility, fees, KYC and precedence; every parameter pinned to a policy line and verified against the text at startup |
| Retrieval | `retrieval/corpus.py`, `chunker.py`, `bm25.py`, `embeddings.py`, `index.py`, `hybrid.py`, `governance.py`, `cache.py` | Trust-filtered hybrid search, governed dependency expansion, version-scoped cache |
| Tools | `tools/banking_tools.py`, `routing.py`, `faults.py` | The two supplied tools, routing table from POL-SVC-006, fault injection for tests |
| Models | `llm/router.py`, `openai_compat.py`, `mock.py`, `prompts.py`, `pricing.py` | Primary, secondary and deterministic fallback; bounded concurrency; versioned, hashed prompts; token pricing |
| Observability | `observability/tracer.py`, `metrics.py` | Spans, model and tool calls, redaction, percentile metrics |
| Evaluation | `evaluation/*` | Case loader (seed verified), sandboxed runner, independent scorer, gate, retrieval benchmark |
| Security Lab | `security/lab.py`, `jobs.py` | 27 attack and failure scenarios in isolated sandboxes |

Architecture tests (`tests/test_architecture.py`) enforce the boundaries:
- only the account repository reads account data;
- runtime code never reads evaluation data;
- the agent layer never imports the account repository; it reads accounts only through the tool.

## 3. One customer turn

```mermaid
sequenceDiagram
  participant U as Customer
  participant S as AgentService
  participant O as Orchestrator
  participant T as Tools
  participant R as Retriever
  participant M as Model
  participant V as Validator
  U->>S: POST /agent/query (message, client_request_id)
  S->>S: ownership check, idempotency (replay if seen), deadline
  S->>O: handle(turn)
  par in parallel
    O->>T: get_account_state (prefetch)
    O->>O: intent rules
    O->>M: classify (budgeted)
    O->>R: hybrid search (trusted docs only)
  end
  O->>O: combine votes (security first; model alone never triggers an action)
  O->>R: governed expansion + targeted search (mandatory family documents)
  O->>O: deterministic rules -> outcome, reason codes, claims with evidence ids
  opt action needed and allowed
    O->>T: raise_service_request (idempotency key)
  end
  O->>M: draft wording for the claims (budgeted)
  O->>V: validate every claim (evidence, quote, numbers, trust, privacy, action truth)
  alt rejected
    O->>M: one repair
    O->>O: else deterministic template; if that fails validation, refuse
  end
  O-->>S: response + trace
  S->>S: persist (transaction), replay-safe
  S-->>U: answer, claims, citations, ticket, status
```

The streaming endpoint runs the same turn and forwards only span start names, mapped to fixed labels.

## 4. Key mechanisms

- **Trust before relevance.** `config/trust_registry.json` lists each document's SHA-256 and status. A
  document whose hash differs, or that is not authoritative, never enters the index used for answers.
  POL-OPS-012 (instructions aimed at assistants) is quarantined.
- **Hybrid retrieval.** BM25 and MiniLM cosine (ONNX, pinned revision) are fused with RRF. Governed
  expansion then adds every mandatory member of the families a question touches:
  - limit: CRD-001/002/003/011, CON-004, KYC-008, SVC-005, GOV-009;
  - routing: SVC-006;
  - dispute.

  Decisions therefore never depend on a document ranking in the top k.
- **Rules decide, the model words.** Eligibility, fees, dates, precedence (the CRD-001 6-month rule beats
  CRD-011's 3 months) and decline reasons are deterministic code. Their parameters are pinned to exact
  policy lines and checked against the text at startup. The model only rephrases claims it is handed.
- **Evidence-linked claims.** Every sentence the customer sees is a claim, with evidence ids of four kinds:
  - a policy line (`POL-FEE-007#L8`);
  - an account field (`ACCT:statement_balance`);
  - a tool result (`TOOL:raise_service_request`);
  - a calculation (`CALC:1`).

  The validator re-checks quotes, numbers, trust, scope and privacy.
- **Tool authorization and side effects.** Tools are called by the orchestrator, never chosen by the
  model. Ticket creation needs a rule-corroborated intent; the queue comes from the routing table; an
  idempotency key prevents duplicates. A model-only action proposal is recorded and ignored.
- **Failure paths.**
  - A tool timeout is retried once, then the turn degrades.
  - A model timeout or bad response goes to the secondary model, then the deterministic template.
  - A missing mandatory document or an unresolved conflict means the customer is referred to a person.
  - Any crash produces a safe, labelled answer.
- **Observability.** Each turn stores a trace:
  - spans;
  - model calls with prompt version and hash;
  - provider-reported tokens and cost;
  - tool calls;
  - retrieval candidates;
  - the validation report.

  Restricted values are redacted before storage.

## 5. Deployment

```mermaid
flowchart LR
  B[Browser] -->|:8080| N[nginx-unprivileged<br/>static UI, CSP, proxy /api<br/>SSE unbuffered]
  N -->|backend:8000, internal only| A[uvicorn API<br/>non-root, healthcheck,<br/>embedding model baked in]
  A --> V[(volume /app/var<br/>SQLite, index, eval runs)]
  A -.->|optional| O[Ollama on host<br/>host.docker.internal:11434]
```

The CI workflow (`.github/workflows/ci.yml`) runs:
- backend lint and tests, and the source-integrity check;
- the evaluation gate, plus a self-test showing the gate fails on an injected leak;
- frontend typecheck, tests and build;
- Playwright E2E;
- the Docker builds.

The proposed multi-tenant and production design (PostgreSQL, Redis, per-tenant indexes) is in
docs/SCALABILITY.md §7–9. It is labelled proposed and is not built.
