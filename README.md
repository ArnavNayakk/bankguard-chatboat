# BankGuard AI: grounded service agent for a banking query

Submission for the BUSINESSNEXT GenAI / LLM Engineer assessment. The agent answers a card customer's
questions from the supplied policy corpus and that customer's own account state, cites every factual claim,
and declines and routes when the corpus does not cover the question. All data is the supplied synthetic set.

## What is in this repository

| The brief asks for | Where it is |
|---|---|
| The agent | `backend/app/agent/` (turn orchestration, intents, evidence, drafting, validation) and `backend/app/retrieval/` (hybrid search) |
| The tool implementations | `backend/app/tools/banking_tools.py`: `get_account_state` and `raise_service_request`, as specified in `data/tools.md` |
| Instructions to run it | [Run it](#run-it), below |
| The extended evaluation set | `evaluations/eval_extended.csv`: the 12 seed cases unchanged, 62 of my own (some written to fail) and 12 holdout cases |
| The results of running it | `evaluations/results/runs/`, one folder per run (`report.md`, `results.csv`, `gate.json`). Summary in [docs/EVALUATION.md](docs/EVALUATION.md) |
| Output for a handful of requests | [docs/SAMPLE_TRACES.md](docs/SAMPLE_TRACES.md): six requests with spans, tokens, latency and errors, from the mock and a live model |

## Run it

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

## 1. What I built

Each customer turn goes through the same pipeline:
- Intent rules, corroborated by the model, pick the topic.
- Hybrid retrieval (BM25 plus MiniLM embeddings, fused with RRF) searches only the documents the trust
  registry accepts. Governed expansion always adds the policies a decision depends on.
- `get_account_state` supplies the account facts.
- Deterministic rules compute every figure and decision from values pinned to a policy line.
- The model drafts structured claims, each carrying evidence ids.
- A validator rejects any claim whose evidence, quote, number, trust or privacy does not check out. The
  model gets one repair attempt, then a deterministic template is used. An unchecked answer is never shown.

Refusal is a designed outcome with reason codes, not a fallback. A question the corpus does not cover is
refused and routed through `raise_service_request`. The injected note POL-OPS-012 is quarantined and never
cited.

When something upstream fails, the customer is told plainly:
- an account-tool timeout gets one retry, then a message saying nothing about the account was used or done;
- a model outage falls through primary, secondary, then the deterministic template.

Every turn writes a trace with spans, provider-reported tokens, latency, prompt-version hashes and errors.
An evaluation runner scores 86 cases with 919 independent safety checks, and its release gate runs in CI. A
small web UI sits on top: a customer assistant, and an operations console for traces, evaluations and
attack scenarios. The UI and the EC2 deployment go beyond the 6-hour time-box. Everything the brief marks
also runs without them, through the API, `pytest` and the gate.

## 2. What I deliberately did not build, and why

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

## 3. What I would do next, given another day

1. Skip the model's classify call when a rule match is strong. That cuts input tokens by about 70%; run
   the gate before and after.
2. Make calculation claims restate their inputs. That fixes the live completeness failures (EX-007, HO-003).
3. Stream validated sentences one claim at a time, so answers appear sooner without showing unchecked figures.
4. Have policy owners review the evaluation cases, and add cases written by someone other than me.
5. Run CD against a disposable instance with a deliberately broken release, to prove the rollback for real.

## 4. What I would not trust, and how you would find out it was wrong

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

## Where each marking dimension is evidenced

| Dimension | Evidence |
|---|---|
| Make | [ARCHITECTURE §3](docs/ARCHITECTURE.md) (one turn, end to end); refusal cases EV-010 to EV-012 and the `unsupported` category |
| Break | [SECURITY §3](docs/SECURITY.md): what the customer saw for corpus injection, a retrieval miss, a tool timeout and a contradictory policy, quoted from a recorded attack run |
| Deploy | Traces and token accounting ([SAMPLE_TRACES](docs/SAMPLE_TRACES.md)); versioned prompts (`prompts/*_v1.txt`, hashed into every trace); the gate in `.github/workflows/ci.yml`, plus a self-test proving it fails on an injected leak; the model fallback chain (SECURITY BRK-3D) |
| Scale | [SCALABILITY](docs/SCALABILITY.md): caching (§2), concurrency (§3), streaming (§4), cost per conversation (§5), a measured benchmark (§6), a 100x corpus (§7), tenancy (§8) |

Further reading: [DESIGN_DECISIONS](docs/DESIGN_DECISIONS.md) · [ASSUMPTIONS](docs/ASSUMPTIONS.md) (corpus
defects found in the audit) · [API](docs/API.md) · [evaluation cases](evaluations/README.md) · [frontend](frontend/README.md)
