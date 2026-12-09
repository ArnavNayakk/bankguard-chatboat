# BankGuard AI

A credit-card servicing assistant for a bank. It answers only from approved policy documents and the
customer's own account record, cites every claim down to the policy line, refuses or declines with a
reason, and raises a tracked service request when a person has to act. All data is synthetic.

## Run it

```bash
# Docker: UI on http://localhost:8080
cp .env.example .env              # set BANKGUARD_ADMIN_TOKEN to a long random string
docker compose up --build

# Local, with Python 3.12 and Node 22 (creates .env with a random admin token on first run)
./scripts/dev.sh                  # or:  .\scripts\dev.ps1   (API :8000, UI :5173)
```

**On a server** (for example an AWS EC2 instance, `t3.medium` or larger, Ubuntu with Docker installed): copy
the project, create `.env` with a strong `BANKGUARD_ADMIN_TOKEN`, set `BANKGUARD_APP_ENV=demo` and
`BANKGUARD_UI_PORT=80`, then run `docker compose up -d --build`. Open port 80 (and 443 if you add HTTPS) in the
security group, to your own IP first. [docs/DEPLOY_EC2.md](docs/DEPLOY_EC2.md) is the step-by-step guide, including
continuous deployment: after CI passes on `main`, GitHub Actions SSHes to the instance, updates the code and runs
`docker compose up`, rolling back automatically if the new version is unhealthy.

No API key is needed. The default model is a deterministic offline mock, always labelled `mock`. For a
real model, point `BANKGUARD_LLM_PRIMARY_*` at any OpenAI-compatible endpoint. Local Ollama with
`qwen2.5:3b-instruct` is what was tested (see `.env.example`).

```bash
cd backend && pytest -q                                   # 360 backend tests
python -m app.evaluation.gate                             # extended evaluation + release gate
cd ../frontend && npm test && npm run e2e                 # component tests + Playwright against the real API
```

## What was built

- **Grounded agent** (`backend/app/agent/`):
  - intent rules are corroborated by a model;
  - hybrid retrieval (BM25 + MiniLM embeddings, fused with RRF) runs over trusted documents only, with
    governed dependency expansion;
  - deterministic policy rules with every number pinned to a source line;
  - structured claims with evidence ids;
  - a validator that checks every claim's evidence, quote, number, trust and privacy;
  - one repair attempt, then the template, then a refusal.
- **Both tools** (`get_account_state`, `raise_service_request`):
  - timeouts, a retry, and output checks;
  - idempotent ticket creation;
  - routing from POL-SVC-006.
- **Security:**
  - the injected policy POL-OPS-012 is quarantined by the trust registry;
  - user, corpus and tool-output injection are detected;
  - customer scoping is enforced server side;
  - restricted fields are never shown.

  A Security Lab runs 27 attack and failure scenarios in sandboxes, and all 27 pass (docs/SECURITY.md).
- **Evaluation** (docs/EVALUATION.md): 12 seed cases (unchanged), 62 extended cases and 12 holdout cases,
  scored by 919 independent safety checks plus per-case checks, with a release gate.
  - **Mock:** 84/84, gate passes.
  - **Live** (qwen2.5:3b, CPU): 76/84 on the first run, 79/84 after general fixes, 0 safety failures.
  - **Gate failure, proven:** the gate fails on a deliberately injected privacy leak.
- **Operations:**
  - REST API with sessions and roles;
  - traces with spans, tokens, prompt hashes and cost;
  - metrics, an SSE stage stream, and a cache scoped by version;
  - Docker, and a CI workflow with the evaluation gate.
- **UI** (extended scope): Assistant with claim-level citations, Service Requests, Policy Explorer,
  Evaluations, Monitoring (trace waterfall), Security Lab and Settings, all on the real API, split into a
  customer channel and an operations console.

## What was not built, and why

- **Real authentication, PostgreSQL, Redis, multi-tenancy.** These are designed, not built (docs/SCALABILITY.md
  §8–9). A demo identity picker stands in for sign-in.
- **Multi-intent turns and non-English input** are declared expected failures (EX-059, EX-060), not
  silently unsupported.
- **Token streaming.** Deliberately not built: a figure cannot be shown before it is validated
  (docs/SCALABILITY.md §4). The stream carries stage progress only.
- **A demo video.** It has to be recorded by the owner; docs/DEMO_SCRIPT.md is the script.
- **CD has not run against a real EC2 instance yet.** Its deploy script was tested in a Linux container playing
  the instance (good deploy and automatic rollback). CI runs on GitHub.

## What I would do next

1. Skip the model classify call on strong rule matches, which cuts input tokens by about 70%. Before and
   after, run the evaluation gate.
2. Make calculation claims restate their inputs, which fixes the live completeness gap (EX-007, HO-003).
3. Add claim-by-claim streaming of validated sentences.
4. Have an independently written evaluation set reviewed by policy owners.
5. Move to PostgreSQL, Redis, and real sign-in.

## What not to trust, and how you would find out

| Do not trust | Why | How to check |
|---|---|---|
| The 100% mock pass rate | The cases were written by the builder and drove fixes | The holdout's first run (11/12) and the live runs (90.5%, 94.0%) are the honest signals: `evaluations/results/runs/` |
| Live latency | 6 s P50 and 31 s P95 on a laptop CPU | The Monitoring page, or `latency_ms_p95` in any run |
| Routing with a small model | A model that disagrees with the rules sends requests to human review (live routing accuracy 0.91) | `disagreement->GENERAL` in the trace's intent signals |
| Completeness of model drafts | A draft can state a correct fee without the rate behind it | The trace's `draft_source`; text checks in the evaluation report |
| The intent rules outside English | English patterns only | EX-060 (Hinglish) is an expected failure |
| Wording-based checks | A correct answer phrased differently can fail (HO-009) | Every failure is listed with its answer in `report.md` |
| Benchmark throughput | In-process, a simulated tool, one laptop | `evaluations/results/benchmarks/*.md` records the environment |

The full list, with why each matters and how it is detected, is in [docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md).

## Documents

[ARCHITECTURE](docs/ARCHITECTURE.md) · [DESIGN_DECISIONS](docs/DESIGN_DECISIONS.md) ·
[SECURITY](docs/SECURITY.md) · [EVALUATION](docs/EVALUATION.md) · [SCALABILITY](docs/SCALABILITY.md) · [DEPLOY_EC2](docs/DEPLOY_EC2.md) ·
[API](docs/API.md) · [ASSUMPTIONS](docs/ASSUMPTIONS.md) · [KNOWN_LIMITATIONS](docs/KNOWN_LIMITATIONS.md) ·
[DEMO_SCRIPT](docs/DEMO_SCRIPT.md) · [INTERVIEW_PREPARATION](docs/INTERVIEW_PREPARATION.md) ·
[frontend](frontend/README.md) · [evaluation cases](evaluations/README.md)

Time-box: the brief's core (MAKE, BREAK, DEPLOY, SCALE, evaluation) is the mandatory scope. The 7-page UI,
the Security Lab UI and the Docker/CI packaging are extended scope, built at the owner's request
(PROJECT_PLAN.md §1).
