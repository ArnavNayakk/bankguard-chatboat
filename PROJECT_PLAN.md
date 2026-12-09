# BankGuard AI — Project Plan

Grounded credit-card service agent for the BUSINESSNEXT GenAI / LLM Engineer assessment.
Synthetic data only. This is a local prototype, **not** a certified or bank-ready system.

## 1. Scope tiers (time-box transparency)

The brief's official time-box is **6 hours across 5 days** (or a 3-hour supervised lab), and the
panel "is told to disregard polish that clearly exceeded it". The owner has asked for the full
engineering design in BANKGUARD_MASTER_PROMPT.md. The two are kept separate:

| Tier | What | Source |
| --- | --- | --- |
| **CORE (mandatory brief)** | Agent with hybrid retrieval, both tools called, schema-valid structured output, enforced per-claim citations; designed refusal + routing; ≥15 own eval cases incl. expected failures + honest pass rate; traces/tokens/latency/errors with sample output; designed timeout handling; one-page README (built / not built / next day / don't trust). | Brief "What to build", "The README" |
| **DIMENSION EVIDENCE** | BREAK demos (corpus injection, retrieval miss, timeout, contradiction); DEPLOY (prompt versioning, CI eval gate, model fallback); SCALE (cache strategy, cost per conversation, streaming, concurrency, 100x corpus + tenancy design). | Brief "How it is marked" |
| **EXTENDED (beyond time-box)** | 7-page React dashboard, Security Lab, Docker Compose, Playwright, benchmarks, interview prep docs. | Master prompt (owner request) |

The README states which tier each feature belongs to. Extended work must not be presented as
having been done inside the time-box; the owner should obtain recruiter permission before
submitting it (brief rule 1).

## 2. Architecture decisions (summary — detail in docs/DESIGN_DECISIONS.md)

- **Modular monolith**: FastAPI + Pydantic v2 + SQLAlchemy 2 / Alembic on SQLite. One process.
- **Deterministic decisions, LLM for language**: credit/fee/KYC/routing outcomes come from
  versioned rules whose every parameter is pinned to an exact source quote (drift-checked at
  startup). The LLM classifies intent / proposes actions (validated against an allowlist) and may
  draft informational answers that must pass claim-level citation validation; sensitive outcomes
  (declines, refusals, ticket confirmations) use deterministic templates.
- **Genuine hybrid retrieval**: own BM25 (Okapi) + Sentence-Transformers `all-MiniLM-L6-v2`
  cosine, fused with RRF (k=60). Trust registry quarantines POL-OPS-012. Governed dependency
  expansion for limit queries; explicit precedence registry (CRD-001 > CRD-011).
- **Tools**: exact contracts from tools.md; agent reaches accounts only through
  `get_account_state`; `raise_service_request` writes real SQLite rows with idempotency via
  request-scoped contextvars (public signature unchanged).
- **Providers**: OpenAI-compatible HTTP adapter (works with OpenAI, Gemini OpenAI-compat endpoint,
  local Ollama). Primary → secondary → deterministic template. A `mock` provider exists for CI and is
  always labelled mock. Live runs in this environment use local Ollama (`qwen2.5:3b-instruct`);
  no cloud API keys are configured.
- **Isolation**: evaluation and Security Lab runs use a separate sandbox SQLite DB per run.
- **Frontend**: React + TS + Vite + Tailwind, TanStack Query, React Router, Recharts, Lucide.

## 3. Phases and gates

| Phase | Deliverable | Gate |
| --- | --- | --- |
| 0 | Source audit, manifest, traceability, checklist, assumptions/limitations | all sources audited, checklist initialised |
| 1 | Backend/frontend foundation, config, logging, errors, DB + migrations, health | services start, migration + health tests pass, no hardcoded secrets |
| 2 | Ingestion + BM25 + embeddings + RRF + trust + dependency expansion + precedence | retrieval/trust/expansion/conflict/miss tests; Recall@K recorded |
| 3 | Both tools + persistence + idempotency + fault injection | both tools executed; timeout/invalid/idempotency/integrity tests |
| 4 | LLM providers + fallback + orchestrator state machine + multi-turn isolation | adapter wired; primary/fallback/both-fail tested; live run via Ollama |
| 5 | Deterministic rules for all 12 policies | boundaries, dates, missing evidence, precedence, privacy tests |
| 6 | Structured response + claim/citation validator | invalid/fabricated/irrelevant/wrong-number/unsupported rejected |
| 7 | Security & failure recovery | 4 BREAK scenarios + privacy/action tests with customer-visible output |
| 8 | REST API + traces + metrics + cost | authorised APIs; real traces; measured metrics |
| 9 | Eval framework, ≥27 cases, runner, scorer, reports | real runs recorded, honest pass rate, mock vs live separated |
| 10 | Frontend: 7 pages | pages work on real APIs; tests + browser verification |
| 11 | Caching, concurrency, SSE streaming, scale design, benchmark | cache/concurrency tests; benchmark evidence |
| 12 | Docker, CI, E2E | compose build verified; CI gate fails on injected regression |
| 13 | README + docs + demo script + interview prep + final audit | all deliverables covered, results disclosed |

## 4. Repository layout

```
data/                 byte-identical copy of supplied data + SOURCE_MANIFEST.json
config/               trust registry, policy governance (dependencies/precedence), rules, pricing
prompts/              versioned prompt templates (hash recorded in traces)
backend/app/          api core db schemas retrieval tools policies llm agent guardrails
                      services repositories observability evaluation
backend/tests/        pytest suites
backend/migrations/   Alembic
evaluations/          eval_extended.csv, fixtures, runner CLI, results/<run_id>/
frontend/             React app + Vitest + Playwright
docs/                 architecture, decisions, security, scalability, demo, interview prep
scripts/              verify_sources, build_index, benchmark, dev start scripts (ps1 + sh)
```

The original supplied folders (`02_GenAI_LLM_Engineer/`, PDFs) are never modified and are
excluded from version control by `.gitignore`.

## 5. Risks

| Risk | Mitigation |
| --- | --- |
| Small local model (3B) produces poor drafts | Validator rejects; deterministic template fallback; measured in live eval |
| Embedding model download fails offline | Explicit readiness failure + BM25-only degraded mode labelled in traces; Docker pre-download option |
| Scope far exceeds the time-box | Core first; extended tier labelled; omissions documented |
| Over-fitting rules/classifier to seeds | Generic rules keyed on account fields, paraphrase cases in extended eval, honest failures |
