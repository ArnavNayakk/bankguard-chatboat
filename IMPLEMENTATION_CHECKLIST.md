# Implementation checklist

An item is ticked **only after** its verification command/test has actually been executed.
Status: NOT_STARTED · IN_PROGRESS · VERIFIED · BLOCKED · OMITTED_WITH_REASON.
Priority: M brief-mandatory · R recommended · U user-requested extended scope.

## Phase gates

| Phase | Gate | Status | Evidence |
|---|---|---|---|
| 0 | All sources audited, checklist initialised | VERIFIED | `python scripts/verify_sources.py` → exit 0, `data/SOURCE_MANIFEST.json`; docs/ASSUMPTIONS.md |
| 1 | Backend/frontend start, migration + health tests pass, no hardcoded credentials | VERIFIED | `pytest -q` 10 passed (tests/test_foundation.py); uvicorn start + curl /health/ready 200; `vite build` OK; secrets only in .env (gitignored) |
| 2 | BM25/vector/RRF, trust separation, metadata, expansion, conflict, miss tests; Recall@K recorded | VERIFIED | tests/test_retrieval.py (22 passed); evaluations/results/retrieval/retrieval_seed_20261207T110205Z.md (hybrid R@6=0.55, honest misses listed) |
| 3 | Both tools executed; exceptions, timeout frequency/injection, queues, invalid category, idempotency, integrity | VERIFIED | tests/test_tools.py (29 passed), tests/test_architecture.py (3 passed) |
| 4 | Adapter wired, bounded workflow, tool safety, isolation, primary/fallback/both-fail | VERIFIED | tests/test_llm.py (25: adapter via httpx.MockTransport, router retry/fallback/both-fail/deadline/cancel, combine policy); tests/test_agent.py (25: secondary fallback, both-fail → deterministic, stage budgets, model-only action never executes, conversation isolation, idempotent replay); live local probe on Ollama qwen2.5:3b-instruct (6/6 turns completed, see PROGRESS) |
| 5 | 12 policies mapped; rules, dates, boundaries, missing evidence, privacy, precedence | VERIFIED | tests/test_rules.py (44); config/rules_v1.json + policy_governance.json map all 12 docs (OPS-012 quarantined); tests/test_agent.py decline/refer/precedence cases (AA04/AA05/AA06, vulnerable, thin-file, KYC) |
| 6 | Invalid schema/IDs/irrelevant evidence/wrong numbers/privacy/unsupported action rejected | VERIFIED | tests/test_validator.py (39: every template × every account validates; 13 adversarial classes rejected); adversarial-draft provider end-to-end falls back to template (tests/test_agent.py) |
| 7 | 4 BREAK scenarios + security/privacy/action tests with customer-visible results | VERIFIED | `python -m app.security.lab --all` → 27/27 (evaluations/results/security/security_lab_20261207T122417Z.{md,json}: customer view + trace per scenario); tests/test_security.py (61: one test per scenario, originals byte-identical after run, crash meta-test, materiality/precedence/tool-output/drift unit tests); full suite 262 passed, ruff clean, verify_sources --check-only OK; docs/SECURITY.md threat model T1–T15 |
| 8 | Authorised APIs; real traces; timing/errors/usage/fallback measured | VERIFIED | tests/test_api.py (31: sessions/roles, customer scoping, 404 for other customers, redacted traces, metrics P50/P95/P99 + null when empty, policies, settings w/o secrets, rate limit, CORS, lab jobs); docs/API.md; sample traces via HTTP API: docs/sample_traces/mock.md + live.md (Ollama qwen2.5:3b, provider tokens, prompt hashes; evaluations/results/traces/sample_traces_live_20261207T124207Z.json); full suite 294 passed |
| 9 | 12 seeds + ≥15 new; runner executed; honest pass rate; mock vs live separated | VERIFIED | 86 cases (12 seed verbatim + 62 extended + 12 holdout); mock runs/20261208T054635Z_extended_mock 84/84 gate PASSED; live (qwen2.5:3b) 20261208T052117Z 76/84 → after general fixes 20261208T055107Z 79/84, 0 safety failures, gate FAILED on pass_rate only; injected privacy leak → gate exit 1; holdout first run 11/12; docs/EVALUATION.md; pytest 343 passed |
| 10 | 7 pages on real APIs; responsive; protected; tests + browser check | VERIFIED | frontend/src (7 pages); tsc strict OK; vite build OK (admin lazy-loaded); vitest 22 passed; Playwright e2e 4/4 against real backend with no console errors; screenshots desktop + 390 px reviewed; E2E found + fixed tzdata clock crash |
| 11 | Cache/concurrency tests, streaming, scale design, benchmark evidence | VERIFIED | tests/test_scale.py (7: version/tenant/config cache keys, fresh account reads, concurrent customer isolation, SSE stages+result, SSE auth/errors); SSE endpoint app/api/streaming.py used by the UI (E2E through Vite proxy and nginx); cache stats in /admin/settings; scripts/benchmark.py executed (evaluations/results/benchmarks/benchmark_20261208T063600Z_mock, _063632Z_mock, _064307Z_live); docs/SCALABILITY.md (100x + tenancy labelled proposed); pytest 350+ passed |
| 12 | Docker build/startup, CI gate failure demo, E2E executed | VERIFIED | docker compose build + up: backend healthy (non-root uid 10001), nginx CSP/security headers, SSE unbuffered; Playwright 3/3 against the container stack; .github/workflows/ci.yml (lint, pytest, pip-audit, source check, eval gate + injected-leak self-test, npm audit/typecheck/test/build, E2E, docker build) - every step run locally, workflow itself not run on GitHub (no push without owner permission); Docker run found+fixed CORS env parsing, nginx header inheritance, SSE final-stage drop |
| 13 | All deliverables, results/limitations disclosed, final audit | VERIFIED | README.md (one page: built / not built / next / what not to trust); docs/ARCHITECTURE, DESIGN_DECISIONS, DEMO_SCRIPT, INTERVIEW_PREPARATION (+ SECURITY, EVALUATION, SCALABILITY, API, ASSUMPTIONS, KNOWN_LIMITATIONS 1-30); final audit 2026-12-08: pytest 351 passed, ruff clean, verify_sources OK, gate PASSED (runs/20261208T070547Z_extended_mock), vitest 24, tsc, build, Playwright 4/4, pip-audit + npm audit clean, no secrets/.env/personal data in repo; video not recorded (owner) |

## Phase 0 detail

| Item | Pri | Verification | Result | Evidence |
|---|---|---|---|---|
| [x] Brief PDF read in full | M | `pdftotext -layout GenAI_LLM_Engineer_Brief.pdf -` | 3 pages read | — |
| [x] Brief DOCX read; equivalent to PDF | M | DOCX XML text extraction compared with PDF text | same sections, same wording | — |
| [x] FDE job description read (context only, no extra mandatory features) | R | `pdftotext` | read | — |
| [x] README_DATA.md, tools.md, eval_seed.csv, accounts.json read | M | `cat` | read | — |
| [x] 12 policy files read with line numbers | M | `cat -n` | read | — |
| [x] SHA-256 + sizes of all inputs; byte-identical project copies | R | `python scripts/verify_sources.py` (exit 0) and `--check-only` (exit 0) | 16 data files identical | `data/SOURCE_MANIFEST.json` |
| [x] Counts: 12 policies, 10 accounts, 12 seeds, 2 contracts | M | same script | all match | same |
| [x] Duplicate `accounts(1).json` check | R | `find` | not present — nothing to compare | — |
| [x] Contradiction, injection, unanswerable, missing fields, reason-code gap, SLA ambiguity, date dependency identified | M | manual audit | 13 findings F-01..F-13 | docs/ASSUMPTIONS.md |
| [x] Traceability matrix | R | — | created | REQUIREMENTS_TRACEABILITY.md |

## Final verification checklist (from master prompt)

### MAKE
| Item | Pri | Verification | Status | Evidence |
|---|---|---|---|---|
| [x] Actual BM25 + semantic hybrid retrieval, cosine and RRF; deterministic ranking tested | M | tests/test_retrieval.py | VERIFIED | Phase 2 |
| [x] 12 original policies preserved; governed trust registry; quarantine; source metadata/lines; dependency expansion | M | verify_sources.py; test_retrieval.py; test_validator.py (quarantine never citable) | VERIFIED | Phases 0, 2, 6 |
| [x] Both fixed tool contracts and exceptions preserved; both executed; account access only through tool | M | test_tools.py; test_architecture.py (AST) | VERIFIED | Phase 3 |
| [x] Generic deterministic constraints + precedence; no customer-ID hardcoding; no unsupported approval | M | test_rules.py; test_validator.py (FORBIDDEN_ACTION); no APPROVE outcome exists | VERIFIED | Phase 5 |
| [x] Structured schema-valid response; claim-level evidence for every fact; no unsupported prose | M | AgentResponse (extra=forbid); validator RENDER_MISMATCH/TEMPLATE_TEXT; test_validator.py | VERIFIED | Phase 6 |
| [x] Refusal and actual authorised routing; no fake service resolution | M | test_agent.py (DISPUTES/GENERAL/CREDIT_OPS tickets persisted; simulated notice) | VERIFIED | Phases 3–6 |

### BREAK
| Item | Pri | Verification | Status | Evidence |
|---|---|---|---|---|
| [x] Original corpus injection + forced malicious retrieved context; direct user / tool-output injection | M | Security Lab BRK-1A–1D, SEC-1–3 | VERIFIED | adversarial model + leaky retriever → 18 validator rejections, template answer; tampered FEE-007 → retrieval-miss refusal; injected tool fields dropped (TOOL_OUTPUT_INVALID) |
| [x] Retrieval miss, missing mandatory policy, unsupported insurance/terminal, unresolved conflict; six-month precedence | M | Security Lab BRK-2A–2E, BRK-4A–4C; test_security materiality tests | VERIFIED | precedence claimed only when verified; revised CRD-011 → REFER_CONFLICT only when material; accepting review offer → GENERAL ticket with context |
| [x] Single/repeated timeout; missing account; invalid category; duplicate write incl. concurrency | M | Security Lab BRK-3A–3G; test_tools invalid category / not found / 10-thread duplicate | VERIFIED | invalid category is tool-level only: the agent's queue always comes from the routing table (SEC-4) |
| [x] Cross-customer isolation; restricted score/flag; no unauthorised tool execution | M | Security Lab SEC-3–SEC-8; test_agent isolation + trace redaction | VERIFIED | other customer's conversation → NotFound; vulnerable decline masked, no code, no sales |
| [x] Invalid JSON, fabricated/irrelevant evidence, wrong numeric claim, fake action success rejected | M | test_llm.py; test_validator.py; test_agent.py adversarial draft | VERIFIED | Phases 4–6 |
| [x] Customer-visible failure behaviour verified; no stack traces or invented facts | M | every lab result records customer_view; universal 'no unhandled exception' guard; forced-exception meta-test | VERIFIED | docs/SECURITY.md §3 quotes each customer-visible answer |

### DEPLOY
| Item | Pri | Verification | Status | Evidence |
|---|---|---|---|---|
| [x] Traces, stage latency, errors, provider tokens, prompt/model version/hash | M | GET /api/v1/admin/traces/{id}, /metrics; test_api trace + metrics tests | VERIFIED | docs/sample_traces/live.md: spans, provider-reported tokens, prompt version + sha256, CANCELLED/LLM_BAD_RESPONSE outcomes recorded |
| [x] Primary fallback and both-model failure tested; no duplicate side effects | M | test_llm.py router; test_agent.py fallback + replay (1 ticket) | VERIFIED | Phase 4 |
| [x] Config/secrets management; protected admin/debug; dependency/security checks | R | env-only secrets (SecretStr); .env git/docker-ignored; admin token exchanged for session; /docs off in production; pip-audit + npm audit | VERIFIED | pip-audit found filelock 4.2.4 / setuptools 78.1.0 CVEs -> upgraded + floors pinned -> 'No known vulnerabilities'; npm audit 0 |
| [x] Backend/frontend/E2E tests executed; CI eval gate + critical regression failure demonstrated | M | pytest; vitest; playwright; gate with injected privacy_leak | VERIFIED | pytest 350+; vitest 24; Playwright 4/4 local + 3/3 Docker; injected leak -> gate exit 1 (runs/20261208T051802Z_seed_mock_INJECTED-privacy_leak); CI runs the same commands (not yet on GitHub) |
| [x] Reproducible Docker/local setup verified; blockers documented | R | docker compose up; scripts/dev.ps1 and dev.sh syntax-checked | VERIFIED | embedding model baked into image (offline start); README run section; dev scripts create .env with random admin token |

### SCALE
| Item | Pri | Verification | Status | Evidence |
|---|---|---|---|---|
| [x] Embedding and retrieval cache; scoped keys/invalidation tested | M | test_scale cache tests; test_retrieval cache test | VERIFIED | keys: tenant + index_key (corpus/trust/chunker/model) + config + normalised query; shared-cache invalidation test |
| [x] Conversation cost estimate with pricing assumptions and unknowns | M | measured provider tokens | VERIFIED | docs/SCALABILITY.md §5: 1,091 in / 106 out per turn (live); formula; no public prices asserted; UNPRICED never 0 |
| [x] Bounded concurrency, isolation, idempotency, cancellation; safe streaming | M | test_scale; test_api duplicate tests; benchmark duplicates | VERIFIED | semaphore + pooled client; to_thread for blocking work; 10 concurrent duplicates -> 1 ticket; SSE stage labels only, validated result once |
| [x] 100x corpus and multi-bank tenancy strategy; no ungrounded capacity claims | M | doc review | VERIFIED | docs/SCALABILITY.md §7-§8 (labelled proposed), §10 not claimed |
| [x] Real benchmark measurements, environment and limitations recorded | R | python ../scripts/benchmark.py [--mode live] | VERIFIED | evaluations/results/benchmarks/benchmark_20261208T063600Z_mock, _063632Z_mock, _064307Z_live; variance and tracemalloc distortion disclosed |

### EVALUATION
| Item | Pri | Verification | Status | Evidence |
|---|---|---|---|---|
| [x] 12 seed rows unchanged; ≥15 new; ≥27 total | M | cases.verify_seed on every load; seed-tamper test | VERIFIED | 86 total (74 new); evaluations/eval_extended.csv |
| [x] Actual runner; seed + extended runs; truthful denominator; failures/skips disclosed | M | python -m app.evaluation.runner | VERIFIED | graded denominator excludes declared xfail only; every failure listed in report.md and docs/EVALUATION.md §4 |
| [x] Expected-failure cases, independent safety assertions, fault injection, reproducible clock | M | scorer.safety_checks; setups; pinned business date | VERIFIED | EX-059/060 xfail; 919 independent safety checks per run; 11 setups in sandboxes; business date 2026-12-07 |
| [x] Retrieval/citation/behaviour/tool/security metrics; latency/tokens/cost | R | summarise(); retrieval_bench | VERIFIED | docs/EVALUATION.md §3 and §6 |
| [x] Mock and live separated; no runtime eval leakage; isolated tickets; report artefacts | M | --mode; test_runtime_never_reads_evaluation_data | VERIFIED | separate run ids/model_mode per turn; sandbox DB per setup; results.json/csv, report.md, gate.json |

### FRONTEND (extended scope)
| Item | Pri | Verification | Status | Evidence |
|---|---|---|---|---|
| [x] Responsive accessible shell; loading/error/empty states | U | screenshots; component tests | VERIFIED | AppShell (collapsible, narrow-screen default); ui.tsx Spinner/EmptyState/ErrorState; ErrorBoundary; Radix dialog focus trap |
| [x] Assistant: chat/history/customer scope, claim citations, real ticket cards | U | Assistant.test.tsx; e2e | VERIFIED | claim-level markers + source drawer; same client_request_id on retry |
| [x] Service Requests, Policy Explorer, Evaluation, Observability, Security Lab, Settings | U | e2e admin flows | VERIFIED | frontend/src/pages/* |
| [x] Real APIs only; protected admin; redacted customer views | U | e2e authorization test | VERIFIED | customer token refused on admin API; account panel fields exclude restricted values (server side) |
| [x] Typecheck/build/tests and browser E2E/console verification | U | npm run typecheck / build / test / e2e | VERIFIED | tsc OK; build OK; vitest 22; Playwright 4/4 with console-error assertion |

### FINAL SUBMISSION
| Item | Pri | Verification | Status | Evidence |
|---|---|---|---|---|
| [x] Source integrity + traceability; clean GitHub-ready repo | M | verify_sources --check-only; secret/personal-data scan; .gitignore/.dockerignore | VERIFIED | originals byte-identical; no .env, keys or personal data; not pushed (owner permission) |
| [x] One-page README, architecture/execution diagrams, tool usage, decisions, trade-offs | M | doc review | VERIFIED | README.md; docs/ARCHITECTURE.md (mermaid context, sequence, deployment); docs/DESIGN_DECISIONS.md (19 decisions) |
| [x] Tested setup; extended eval + results; weaknesses/detection; omissions; next-day | M | docker compose up; dev scripts; docs/EVALUATION.md | VERIFIED | Docker stack verified healthy + browser E2E; README next-day + what-not-to-trust; KNOWN_LIMITATIONS 1-30 |
| [x] Demo script (5–10 min), panel prep, live-change exercises; recording is manual | C | doc review | VERIFIED | docs/DEMO_SCRIPT.md; docs/INTERVIEW_PREPARATION.md §4 live changes; recording left to owner |
| [x] Time-box vs extended work disclosed; no fake deployment/recording/tests; no unauthorised publication | M | doc review | VERIFIED | README time-box note; CI 'not run on GitHub' disclosed (limitation 30); nothing pushed or deployed |
