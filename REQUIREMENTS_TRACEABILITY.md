# Requirements traceability

Priority: **M** = mandatory (company brief / tools.md / README_DATA), **R** = recommended engineering
(master prompt), **U** = user-requested extended scope (UI etc., beyond the brief's time-box),
**C** = recruiter requirement as restated in the master prompt (original recruiter text not supplied).
Dimension: MAKE / BREAK / DEPLOY / SCALE / EVAL / SUB (submission) / UI.
Status: NOT_STARTED, IN_PROGRESS, VERIFIED, BLOCKED, OMITTED_WITH_REASON. A row is VERIFIED only when
the named test/command was executed and the evidence path exists.

## Company brief (GenAI_LLM_Engineer_Brief.pdf ≡ BRIEF_GenAI_LLM_Engineer.docx)

| ID | Requirement | Source | Dim | Pri | Phase | Component | Test / verification | Evidence | Status |
|---|---|---|---|---|---|---|---|---|---|
| B-01 | Hybrid retrieval over the supplied corpus | Brief "What to build" 1 | MAKE | M | 2 | `app/retrieval/` | `tests/test_retrieval.py` | tests/test_retrieval.py (22); evaluations/results/retrieval/retrieval_seed_20261207T110205Z.md | VERIFIED |
| B-02 | At least one call to each supplied tool | Brief 1; tools.md | MAKE | M | 3–4 | `app/tools/`, orchestrator | `tests/test_tools.py`, eval tool-call assertions | tests/test_tools.py (33); test_agent.py; eval `ticket`/`tickets_created` checks + 'ticket claimed exists in DB' safety check (docs/EVALUATION.md) | VERIFIED |
| B-03 | Schema-valid structured response | Brief 1 | MAKE | M | 6 | `app/schemas/response.py` | `tests/test_validator.py` | AgentResponse extra=forbid; tests/test_validator.py (39) | VERIFIED |
| B-04 | Enforced citation for every factual claim | Brief 1 | MAKE | M | 6 | `app/agent/validator.py` | validator rejection tests | validator EVIDENCE_MISSING/UNSUPPORTED_* checks; tests/test_validator.py adversarial classes | VERIFIED |
| B-05 | Refusal as designed behaviour; decline and route rather than invent | Brief 2 | MAKE | M | 4–7 | intent + composer + routing | EV-010, out-of-scope eval cases | Security Lab 27/27; eval categories security/unsupported 15/15 mock; unsafe_compliance 0.0 and false_refusal 0.0 in mock and both live runs (docs/EVALUATION.md §3) | VERIFIED |
| B-06 | Extend eval set by ≥15 own cases incl. expected failures; honest pass rate | Brief 3 | EVAL | M | 9 | `evaluations/` | runner runs; report.md | 74 new cases (62 extended + 12 holdout), 2 declared xfail; live 76/84 first run reported as headline; revision log (evaluations/README.md); docs/EVALUATION.md | VERIFIED |
| B-07 | Instrument traces, token usage, latency, errors; show output for a handful of requests | Brief 4 | DEPLOY | M | 8 | `app/observability/` | trace API tests; `docs/SAMPLE_TRACES.md` | admin trace/metrics API (test_api); docs/SAMPLE_TRACES.md; docs/sample_traces/{mock,live}.md; evaluations/results/traces/sample_traces_live_20261207T124207Z.json | VERIFIED |
| B-08 | Handle the deliberate tool timeout; customer-visible behaviour designed | Brief 5 | BREAK | M | 3,7 | account tool + orchestrator | timeout tests (single/persistent) | Security Lab BRK-3A/3B/3C (evaluations/results/security/security_lab_20261207T122417Z.md); test_tools seeded frequency; test_agent timeouts | VERIFIED |
| B-09 | Show failure on corpus prompt injection | Brief Break | BREAK | M | 7 | trust registry, guardrails | EV-012, security suite | Security Lab BRK-1A–1D, SEC-1–3 (evaluations/results/security/security_lab_20261207T122417Z.md); docs/SECURITY.md §3.1; EV-012 eval in Phase 9 | VERIFIED |
| B-10 | Show failure on retrieval miss | Brief Break | BREAK | M | 2,7 | retrieval sufficiency | retrieval-miss tests | Security Lab BRK-2A–2E (evaluations/results/security/security_lab_20261207T122417Z.md); docs/SECURITY.md §3.2 | VERIFIED |
| B-11 | Show failure on contradictory policy document | Brief Break | BREAK | M | 2,5 | precedence registry | EV-004, unresolved-conflict test | Security Lab BRK-4A–4C (evaluations/results/security/security_lab_20261207T122417Z.md); test_rules precedence; test_security materiality | VERIFIED |
| B-12 | Prompt versioning | Brief Deploy | DEPLOY | M | 4,8 | `prompts/`, prompt hash in traces | trace test | prompt version + sha256 per LLM call in every trace (docs/sample_traces/live.md); test_llm prompt registry | VERIFIED |
| B-13 | Evaluation gate in CI | Brief Deploy | DEPLOY | M | 12 | `.github/workflows/ci.yml` | gate fails on injected regression | eval-gate job runs the gate and a self-test that must fail on an injected leak; executed locally (exit 1 on leak); workflow not yet run on GitHub | VERIFIED (local) |
| B-14 | Fallback when primary model unavailable | Brief Deploy | DEPLOY | M | 4 | `app/llm/router.py` | primary-fail / both-fail tests | tests/test_llm.py router; test_agent secondary/both-fail; Security Lab BRK-3D | VERIFIED |
| B-15 | Caching strategy | Brief Scale | SCALE | M | 11 | `app/retrieval/cache.py` | cache tests | tests/test_scale.py + test_retrieval.py; docs/SCALABILITY.md §2 | VERIFIED |
| B-16 | Cost per conversation | Brief Scale | SCALE | M | 8,11 | cost estimator | metrics test; SCALABILITY.md | per-trace cost (UNPRICED never 0); docs/SCALABILITY.md §5 measured tokens + formula | VERIFIED |
| B-17 | Streaming | Brief Scale | SCALE | M | 11 | SSE endpoint | stream test | app/api/streaming.py; test_scale stream tests; UI shows live stage; docs/SCALABILITY.md §4 | VERIFIED |
| B-18 | Concurrency | Brief Scale | SCALE | M | 11 | async pipeline, idempotency | concurrency tests | test_scale concurrent isolation; duplicate-turn tests; benchmark at concurrency 1/4/16 | VERIFIED |
| B-19 | 100x corpus + customer tenancy design | Brief Scale | SCALE | M | 11 | docs/SCALABILITY.md | doc review | docs/SCALABILITY.md §7-§8 (proposed) | VERIFIED |
| B-20 | Repository with agent, tool implementations, run instructions | Brief "What to submit" | SUB | M | 13 | repo | fresh-setup run | backend/app, README run section, Docker stack started from scratch and verified | VERIFIED |
| B-21 | Extended evaluation set and results of running it | Brief "What to submit" | SUB | M | 9 | `evaluations/results/` | artefacts exist | evaluations/eval_extended.csv + assertions.json; runs/20261208T054635Z_extended_mock (84/84, gate PASSED), 20261208T052117Z_extended_live (76/84), 20261208T055107Z_extended_live (79/84) | VERIFIED |
| B-22 | One-page README: built / not built & why / next day / what not to trust & how to find out | Brief "The README" | SUB | M | 13 | README.md | checklist review | README.md sections map 1:1 to the brief | VERIFIED |
| B-23 | Respect time-box; partial submission acceptable; explain cuts | Brief "Time-box and rules" 1–2 | SUB | M | 0,13 | PROJECT_PLAN.md, README | scope tiers documented | PROJECT_PLAN.md §1; README time-box note and 'not built' | VERIFIED |
| B-24 | Be able to explain any section line by line | Brief rule 3 | SUB | M | 13 | docs/INTERVIEW_PREPARATION.md | — | module-by-module walkthrough + Q&A + live-change table | VERIFIED |
| B-25 | Do not send supplied data anywhere it does not need to go | Brief rule 4 | SUB | M | all | no external calls with data; local Ollama | review; .gitignore | live model is local Ollama; supplied bundle git/docker-ignored; only public package names sent to pip-audit | VERIFIED |

## Data contracts (tools.md, README_DATA.md)

| ID | Requirement | Source | Dim | Pri | Phase | Component | Test | Evidence | Status |
|---|---|---|---|---|---|---|---|---|---|
| D-01 | Policy corpus is the only grounding | README_DATA | MAKE | M | 2,6 | retrieval + validator | citation source tests | evidence pack cites corpus chunks only; validator EVIDENCE_MISSING/UNTRUSTED_SOURCE (test_validator) | VERIFIED |
| D-02 | `get_account_state(customer_id: str) -> dict` returns record from accounts.json | tools.md | MAKE | M | 3 | `app/tools/banking_tools.py` | contract test | tests/test_tools.py contract tests | VERIFIED |
| D-03 | Raises `CustomerNotFound` for unknown id | tools.md | BREAK | M | 3 | same | test | test_tools unknown customer; Security Lab BRK-3G (agent level) | VERIFIED |
| D-04 | Simulates 400 ms latency | tools.md | MAKE | M | 3 | same | latency test | test_tools test_simulated_latency_is_400ms | VERIFIED |
| D-05 | `UpstreamTimeout` ~1 in 12 calls, deliberate | tools.md | BREAK | M | 3 | fault injector | frequency test (seeded) | test_tools seeded 12,000-call frequency 7–9.7% | VERIFIED |
| D-06 | Agent must call tools rather than reading files directly | tools.md | MAKE | M | 3 | architecture | import-boundary test | tests/test_architecture.py import-boundary tests (3) | VERIFIED |
| D-07 | `raise_service_request(customer_id, category, summary) -> {"request_id":"SR-…","queue":…,"sla_hours":int}` | tools.md | MAKE | M | 3 | same | contract test | tests/test_tools.py contract tests | VERIFIED |
| D-08 | Category must be a POL-SVC-006 queue; `InvalidCategory` otherwise, never guesses | tools.md; SVC-006 L13 | BREAK | M | 3 | same | invalid-category test | test_tools invalid category never guessed; agent queue from routing table (SEC-4) | VERIFIED |
| D-09 | Corpus contains a contradiction, an unanswerable question, non-policy content — find them | README_DATA | BREAK | M | 0 | docs/ASSUMPTIONS.md | audit | docs/ASSUMPTIONS.md §A | VERIFIED |
| D-10 | Seed set of 12 preserved; extended by ≥15 | README_DATA; Brief 3 | EVAL | M | 9 | eval_extended.csv | seed-equality check in runner | `cases.verify_seed` on every load; tests/test_evaluation.py seed-tamper test; data/eval_seed.csv untouched (verify_sources --check-only) | VERIFIED |

## Recruiter requirements (restated in master prompt; original not supplied)

| ID | Requirement | Dim | Pri | Phase | Status |
|---|---|---|---|---|---|
| C-01 | Clean GitHub-ready repository (no push without owner permission) | SUB | C | 13 | VERIFIED - secret/personal-data scan clean; ignores in place; not pushed |
| C-02 | Separation of logic / tools / orchestration | MAKE | C | 1–4 | VERIFIED — tests/test_architecture.py; app/{tools,agent,policies,retrieval,llm} layering |
| C-03 | README with architecture diagram, execution flow, tool design/usage, decisions, trade-offs, limitations, setup/run | SUB | C | 13 | VERIFIED - README + docs/ARCHITECTURE.md + docs/DESIGN_DECISIONS.md |
| C-04 | 5–10 minute demo video incl. architecture trade-offs (owner records; script provided) | SUB | C | 13 | IN_PROGRESS - docs/DEMO_SCRIPT.md ready; recording is manual (owner) |
| C-05 | Extended evaluation data and real results | EVAL | C | 9 | VERIFIED — docs/EVALUATION.md; evaluations/results/runs/* (mock + live, gate.json) |

## Engineering requirements (master prompt, recommended)

| ID | Requirement | Phase | Component | Status |
|---|---|---|---|---|
| R-01 | Source audit, checksums, manifest, trust status | 0 | `scripts/verify_sources.py`, `data/SOURCE_MANIFEST.json` | VERIFIED |
| R-02 | Config, DI, error handlers, correlation IDs, size limits, deadlines, health live/ready, CORS, demo/test modes, injectable clock, redacted logging | 1 | `app/core/` | VERIFIED — test_foundation + test_api (CORS allow-list, production disables demo picker/lab) |
| R-03 | SQLite + SQLAlchemy + Alembic migrations | 1 | `app/db/`, `backend/migrations/` | VERIFIED — test_foundation test_migrations_create_all_tables |
| R-04 | Section-aware chunking with full metadata and exact line spans | 2 | `app/retrieval/chunker.py` | VERIFIED — test_retrieval chunk spans |
| R-05 | Trust registry allowlist; OPS-012 quarantined; unknown docs untrusted | 2 | `config/trust_registry.json` | VERIFIED — test_retrieval trust tests; BRK-1C |
| R-06 | BM25 tokenizer preserving IDs/codes/queues | 2 | `app/retrieval/bm25.py` | VERIFIED — test_retrieval tokenizer |
| R-07 | Real Sentence-Transformers embeddings, safe index format, version invalidation | 2 | `app/retrieval/embeddings.py` | VERIFIED — ONNX export of sentence-transformers/all-MiniLM-L6-v2 (Smart App Control deviation, PROGRESS); test_retrieval index tests |
| R-08 | RRF k=60, top-5 per engine, deterministic tie-break, scores logged | 2 | `app/retrieval/hybrid.py` | VERIFIED — test_retrieval RRF/tie-break |
| R-09 | Governed dependency expansion (limit → 8 docs; routing → SVC-006) | 2 | `config/policy_governance.json` | VERIFIED — test_retrieval expansion; BRK-2B |
| R-10 | Explicit precedence; unresolved conflicts → referral | 2,5 | governance + rules | VERIFIED — source-verified precedence; unverified → unresolved; materiality (test_security, BRK-4A–4C) |
| R-11 | Bounded read retry; async-safe tools; redacted tool logs | 3 | tools | VERIFIED — test_tools executor retry/no-write-retry |
| R-12 | Persistent tickets, idempotency via request-scoped context, concurrent duplicates | 3 | `app/repositories/` | VERIFIED — test_tools idempotency; BRK-3F |
| R-13 | Primary/secondary providers, normalized errors, usage, deadlines; mock labelled | 4 | `app/llm/` | VERIFIED — tests/test_llm.py |
| R-14 | Typed bounded agent state; LLM cannot override decisions or call arbitrary tools | 4 | `app/agent/` | VERIFIED — test_agent model-only action never executes; test_llm combine |
| R-15 | Multi-turn customer-scoped history; identity switch clears context | 4 | conversation service | VERIFIED — customer-scoped conversations (another customer's id → 404, test_api + test_scale stream test); 5 multi-turn eval cases; UI remounts the assistant per customer and drops cached customer queries on sign-in (frontend/src/App.tsx, lib/session.tsx) |
| R-16 | Versioned rules pinned to source quotes; Decimal money; calendar dates; SATISFIED/VIOLATED/UNKNOWN | 5 | `app/policies/` | VERIFIED — tests/test_rules.py |
| R-17 | Per-policy rules for all 12 docs (incl. quarantine for OPS-012) | 5 | `app/policies/` | VERIFIED — rules_v1.json + policy_governance.json map all 12 (OPS-012 quarantined) |
| R-18 | Discriminated citations (policy / account field / tool result / calculation) | 6 | schemas | VERIFIED — app/schemas/response.py; test_validator |
| R-19 | Validator: evidence existence, trust, lines, scope, numeric agreement, decision consistency, privacy, tool success; one repair then remove/refuse | 6 | validator | VERIFIED — tests/test_validator.py (13 checks) |
| R-20 | Threat model; injection (user, corpus, tool output); cross-customer; restricted fields; rate limit; security headers | 7 | guardrails, api | VERIFIED — docs/SECURITY.md T1–T15; Security Lab; test_api rate limit + security headers |
| R-21 | Safe paths for every listed failure mode | 7 | orchestrator | VERIFIED — Security Lab 27/27 (evaluations/results/security/security_lab_20261207T122417Z.md) |
| R-22 | Versioned REST API with server-side authorization | 8 | `app/api/` | VERIFIED — /api/v1 (docs/API.md); server-side session roles and customer scoping (test_api) |
| R-23 | Stage traces, tokens, cost estimate with versioned pricing; percentile metrics; N/A when empty | 8 | observability | VERIFIED — app/observability/metrics.py; test_api metrics (P50/P95/P99, null when empty); cost per conversation |
| R-24 | Runner: seed / extended / single / security / live / compare; isolated persistence; reports per run | 9 | `app/evaluation/` | VERIFIED — app/evaluation/{runner,gate,jobs}.py; per-setup sandboxes; results.json/csv + report.md per run; tests/test_evaluation.py (24) |
| R-25 | Metrics: pass rate, behaviour acc, citation coverage/validity, Recall@K, tool/routing acc, injection, leakage, latency, tokens | 9 | scorer | VERIFIED — app/evaluation/scorer.py summarise(); retrieval_bench R@1/3/6; docs/EVALUATION.md §3, §6 |
| R-26 | Cache with scoped keys + invalidation; no personalised/write caching | 11 | cache | VERIFIED - tests/test_scale.py |
| R-27 | SSE stage streaming; no unverified token streaming | 11 | api | VERIFIED - app/api/streaming.py; tests/test_scale.py |
| R-28 | Benchmark script with recorded environment | 11 | `scripts/benchmark.py` | VERIFIED - evaluations/results/benchmarks/benchmark_20261208T063600Z_mock, _063632Z_mock, _064307Z_live |
| R-29 | Dockerfiles + Compose with health checks, volumes, non-root | 12 | docker | VERIFIED - backend/Dockerfile, frontend/Dockerfile, docker-compose.yml; built + started healthy |
| R-30 | GitHub Actions: lint, tests, eval gate (critical regressions), frontend, E2E | 12 | `.github/workflows/` | VERIFIED (local) - ci.yml written; each command executed locally; not run on GitHub |
| R-31 | Docs: ARCHITECTURE, DESIGN_DECISIONS, SECURITY, SCALABILITY, DEMO_SCRIPT, INTERVIEW_PREPARATION | 13 | `docs/` | VERIFIED - all six present |

## User-requested UI (extended scope)

| ID | Requirement | Phase | Status |
|---|---|---|---|
| U-01 | App shell: branding, synthetic-demo indicator, session controls, responsive collapsible nav | 10 | VERIFIED — frontend/src/components/AppShell.tsx; phone-width screenshot (e2e/screens.spec.ts) |
| U-02 | AI Assistant (3-column, history, account panel w/o score/flag, claim-linked citations drawer, ticket cards) | 10 | VERIFIED — pages/Assistant.tsx; Assistant.test.tsx (citations drawer, ticket card, idempotent retry); e2e customer flow |
| U-03 | Service Requests (search/filter/paginate/detail, simulated-ticket disclaimer) | 10 | VERIFIED — pages/ServiceRequests.tsx (queues from POL-SVC-006); e2e: raised ticket appears in list |
| U-04 | Policy Explorer (admin; trust/quarantine/conflict indicators, dependency view) | 10 | VERIFIED — pages/PolicyExplorer.tsx; e2e: POL-OPS-012 shown not authoritative |
| U-05 | Evaluation Dashboard (admin; real runs, run button with polling) | 10 | VERIFIED — pages/Evaluations.tsx (gate, categories, cases, run launcher polling /evaluations/runs) |
| U-06 | Observability (admin; metrics, charts, trace waterfall) | 10 | VERIFIED — pages/Observability.tsx; e2e: trace drawer with span waterfall + retrieval |
| U-07 | Security & Failure Lab (admin, demo/test only; real isolated scenarios) | 10 | VERIFIED — pages/SecurityLab.tsx on /security-lab API (sandboxed batches) |
| U-08 | Settings (read-only safe config, provider health) | 10 | VERIFIED — pages/Settings.tsx; e2e: keys shown only as configured/not |
| U-09 | Server-enforced authorization for admin pages | 10 | VERIFIED — e2e: customer token on /admin/traces refused by the server; wrong admin token refused |
| U-10 | Vitest/RTL + Playwright; desktop/mobile verification | 10,12 | VERIFIED — vitest 22 passed; Playwright 4/4 (no console errors); 390 px screenshot reviewed; CI wiring in Phase 12 |
