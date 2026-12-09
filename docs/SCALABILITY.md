# Scalability, caching, concurrency and cost

What is implemented and tested, what was measured on this machine, and what is a **proposed** design for
larger scale. Proposals are labelled. No capacity figure here should be read as a production claim.

## 1. Summary

| Concern | State | Evidence |
|---|---|---|
| Retrieval and query-embedding cache, with scoped keys and invalidation | Implemented | `app/retrieval/cache.py`, `hybrid.py`; `tests/test_scale.py`, `test_retrieval.py` |
| Account data and actions never cached | Implemented | `test_account_data_is_read_fresh_every_turn` |
| Async request path; blocking work in threads; bounded model concurrency; deadlines | Implemented | `orchestrator.py` (`asyncio.to_thread`), `llm/openai_compat.py` (semaphore, pooled client) |
| Concurrent customers isolated; duplicate writes made idempotent | Implemented | `test_concurrent_turns_for_different_customers_stay_isolated`; `test_concurrent_duplicate_first_turns_create_one_ticket`; benchmark |
| Streaming | Implemented: stage progress over SSE, never model tokens | `app/api/streaming.py`; `tests/test_scale.py`; E2E through the Vite proxy |
| Cost per conversation | Measured tokens; priced only where a contract rate exists | §5 |
| Benchmark | Executed (offline, plus a small live sample) | `scripts/benchmark.py`; `evaluations/results/benchmarks/` |
| 100x corpus | Proposed design | §7 |
| Multi-bank tenancy | Proposed design (tenant id already in cache keys) | §8 |

## 2. Caching

**What is cached** (non-personalised data, immutable for a given version):

| Cache | Key | Why |
|---|---|---|
| Retrieval results | tenant, `index_key`, retrieval-config hash, k values, trust filter, normalised query | Identical questions are common ("late fee?"). A hit skips BM25, the query embedding and the vector scan |
| Query embeddings | tenant, embedding model id **with revision**, normalised query | The ONNX encode is the most expensive retrieval step |
| Index vectors on disk | `index_key` = hash of corpus content, trust registry, chunker version and embedding model | Restarts load vectors instead of re-encoding (`var/index/<index_key>/`, loaded with `allow_pickle=False`) |

**Invalidation is by key, not by expiry.** The key carries everything that changes a result:
- **A policy edit or trust change** produces a new corpus version, hence a new `index_key`. Old entries become
  unreachable.
- **A new embedding model or revision** changes both keys.
- **A changed retrieval setting** (k, RRF constant) changes the config hash.

So even a cache shared across instances could never serve a stale result. `test_policy_change_makes_old_cache_entries_unreachable`
proves this with one cache shared by two retrievers: one built on the original corpus, one on an edited copy.
`test_cache_keys_separate_tenants_and_retrieval_config` proves tenant and config isolation.

**Never cached:**
- **Account state.** It is read through the tool on every turn, so a limit decision never uses stale balances or
  dates (`test_account_data_is_read_fresh_every_turn`).
- **Rule decisions, composed answers, and anything per-customer.**
- **Write actions.** Ticket creation is protected by **idempotency records**, which are not a cache. A replay
  returns the stored result of a request that really happened. A cache would return a result computed for a
  different request.

**Where it lives.** The cache is an in-process LRU (512 entries per cache) with hit and miss counters, shown
on the Settings page (`GET /admin/settings` → `caches`). With several API instances, each keeps its own
cache. That is correct, because keys are version-scoped, just less efficient. Redis becomes worth it when
instances multiply and hit rates fall; the keys already carry tenant and version.

**Measured:** uncached retrieval 2–4 ms P50 on 17 chunks; cached under 0.1 ms; hit rate 0.80 on a workload
that repeats each query five times. The 0.80 is a property of that workload, not a production prediction.

## 3. Concurrency

- **Async request path.** FastAPI on uvicorn. The agent pipeline is `async`.
- **Blocking work is off the event loop.** `asyncio.to_thread` runs:
  - retrieval: BM25, the ONNX query embedding, and the numpy dot product;
  - the account and ticket tools;
  - evaluation and lab jobs.
- **Model concurrency is bounded.** The OpenAI-compatible adapter has an `asyncio.Semaphore`
  (`BANKGUARD_LLM_MAX_CONCURRENCY`, default 4) and a pooled `httpx.AsyncClient`, with connection reuse and
  `max_connections = 2 × concurrency`. Excess calls queue instead of overloading the provider.
- **Deadlines propagate.** There is a whole-request deadline (`request_deadline_s`), plus classify and
  compose stage budgets taken from the time remaining. When a budget runs out, the request falls back to
  the deterministic path, and a slow model can never hold a request open indefinitely. A cancelled model
  call is recorded as cancelled, never as successful (`test_attempt_cancelled_by_caller_budget_*`).
- **Writes are transactional and idempotent.**
  - SQLAlchemy sessions commit or roll back as a unit.
  - The ticket tool uses an idempotency key (conversation + client_request_id) under a unique constraint.
  - A double-submitted first turn maps to one conversation id, derived from the customer and the request id.
  - The benchmark sent 10 identical concurrent turns: 1 ticket was created and 9 replayed responses
    returned. The same is tested in `test_api.py`.
- **Isolation.** `test_concurrent_turns_for_different_customers_stay_isolated` runs five customers'
  turns concurrently, with real tool latency. Each answer cites that customer's own balance, contains no
  other customer's name, and has its own conversation.
- **Not cancelled on disconnect.** A streaming client that goes away does not cancel its turn. The turn
  finishes and is stored, so a retry with the same request id replays it, instead of half-writing a ticket.

**Bottlenecks found by the benchmark (§6):**
- **The thread pool.** The simulated account tool sleeps 400 ms in a worker thread. At concurrency 16,
  tool sleeps and retrieval compete for the default thread pool (about 16 threads on this machine), so P50
  rises from 0.43 s to about 0.6 s. A real tool would be an async HTTP call and would not hold a thread.
- **SQLite allows a single writer.** That is fine for this prototype. Beyond it, PostgreSQL (§9).

## 4. Streaming: progress, not tokens

`POST /api/v1/agent/query/stream` (SSE) emits:
1. `stage` events while the pipeline runs: "Checking your account", "Searching the bank's policies",
   "Checking every statement against its source", and so on;
2. **one** `result` event with the validated answer, in exactly the shape of `POST /agent/query`.

**Why not token streaming.** Every figure the customer sees must pass the validator: evidence exists, the
quote matches, numbers agree, the source is trusted, nothing private leaks. A sentence cannot be validated
until it is complete. Streaming raw tokens would show figures that might then be withdrawn, and in a bank a
retracted "your fee is 1,200" is worse than a short wait.

**The perceived-latency cost** is real: with the live CPU model the customer waits about 6 s P50 for any
text. The stage labels make that wait legible. The assistant UI shows them live.

**Security:**
- the stream is scoped to the customer's session;
- stage events carry only fixed labels (no message text, numbers or account data);
- input errors and someone else's conversation id return normal HTTP errors before any stream opens
  (`test_stream_*`).

**Next step (not built): claim-by-claim streaming,** sending each claim once it alone has passed
validation, which moves first text earlier without showing anything unverified.

## 5. Cost per conversation

**Measured tokens**, as reported by the provider, from the live evaluation `20261208T055107Z_extended_live`
with qwen2.5:3b-instruct:

| Per model-using turn | Mean | Median | Max |
|---|---|---|---|
| Input tokens (classify + compose prompts) | 1,091 | 776 | 2,091 |
| Output tokens | 106 | 55 | 379 |

The prompt is bounded: history is the last 3 customer messages, at most 300 characters each, and evidence
is capped by `final_k`. So cost per turn does not grow with conversation length.

**Formula:**

```text
cost per conversation = turns × (1,091 × P_in + 106 × P_out) / 1,000,000
```

`P_in` and `P_out` are the provider's prices per million tokens. `config/pricing.json` deliberately asserts
no public prices. A model without a contracted rate is reported as **UNPRICED** (cost N/A), never as 0.

**An illustration only, not a quote:** at a hypothetical $0.50 / 1M input and $1.50 / 1M output, a
4-turn conversation costs 4 × (1,091 × 0.50 + 106 × 1.50) / 1e6 ≈ **$0.0028**.

Local Ollama has no API charge. Hardware, energy and hosting costs are not included, and they dominate at
this tier.

**Levers, in order of effect:**
1. Skip the model classify call when a strong rule matches. It is about 770 input tokens per turn, and
   rules win on strong matches anyway.
2. Use `compose_mode=template` for decline and referral paths. These are already deterministic.
3. Cache classification of normalised, identity-free questions, scoped like retrieval.
4. Use a smaller prompt for classify.

None of these is applied yet. Each would need an evaluation run before and after.

## 6. Benchmark (measured)

`scripts/benchmark.py`, run from `backend/`. It runs in-process in a fresh temporary state directory and
records the environment with every result (`evaluations/results/benchmarks/`).

**Environment:**
- Windows 11, Python 3.12.9, Intel 12 logical CPUs;
- 12 documents / 17 chunks, ONNX embeddings;
- account tool 400 ms with an 8.3% timeout rate, seeded, with 1 retry;
- deterministic mock model; business date pinned.

Offline runs `benchmark_20261208T063600Z_mock` and `benchmark_20261208T063632Z_mock`, 48 turns per level,
mixed questions over 10 customers, including dispute turns that write tickets:

| Concurrency | Turns/s (run 1 / run 2) | P50 | P95 | Errors |
|---|---|---|---|---|
| 1 | 2.41 / 2.48 | 0.42–0.44 s | 0.84 s | 0 |
| 4 | 9.30 / 10.05 | 0.42–0.44 s | 0.82–0.84 s | 0 |
| 16 | 18.36 / 19.74 | 0.54–0.62 s | 1.00–1.04 s | 0 |

- **Latency is dominated by the simulated 400 ms tool.** The P95 is about one extra tool attempt (the
  seeded timeouts plus a retry).
- **Throughput scales almost linearly to 4, and sub-linearly to 16** (the thread-pool bottleneck in §3).
- **Python heap peak** over a separate 16-turn pass is 0.3 MB (tracemalloc). Native memory (ONNX, numpy)
  and process RSS were not measured, because psutil is not installed.
- **Earlier runs, kept for transparency:**
  - `benchmark_20261208T063354Z_mock` was taken with tracemalloc active during the latency runs. That
    slowed concurrency 16 to 7.7 turns/s, with 2 degraded turns. The script now measures memory in a
    separate pass.
  - A first run measured 20.6 turns/s at concurrency 16. Its file was replaced after a labelling fix, so
    that figure has no artefact and is not used above.

### 6.1 Live sample (qwen2.5:3b-instruct via local Ollama, CPU)

`benchmark_20261208T064307Z_live`: a deliberately small sample of 6 turns per level, because each turn
takes seconds.

| Concurrency | Turns/s | P50 | P95 | Statuses |
|---|---|---|---|---|
| 1 | 0.05 | 12.1 s | 41.0 s | 6 completed |
| 3 | 0.07 | 35.2 s | 56.0 s | 4 completed, 2 degraded |

- **Concurrency buys little throughput here.** It mostly adds queueing: the local model serves requests
  almost one at a time on CPU.
- **Requests over budget degrade safely.** At concurrency 3, two turns exceeded their stage budgets and fell
  back to the deterministic template.
- **Duplicate handling held with live model calls:** 3 concurrent copies created 1 ticket.
- **The 6-turn sample is too small for stable percentiles.** Its mix (limit, dispute, KYC) is heavier than
  the evaluation's average, which is why its P50 is above the evaluation's 6.3 s.
- **Conclusion:** at this hardware tier the model, not the application, is the capacity limit (known
  limitation 28).

## 7. 100x corpus: proposed design

Today: 12 documents, 17 chunks, all in memory. At 100x (about 1,200 documents, about 2,000 to 5,000 chunks):

- **Vectors.** 5,000 × 384 float32 is about 7.7 MB. A brute-force dot product is still around a
  millisecond, so the in-memory design holds. Beyond about 100k chunks, move to an ANN index (FAISS HNSW
  or pgvector), with the same trust filter applied *before* ranking.
- **BM25** stays in memory at this size. For millions of chunks, use a search engine (OpenSearch) with
  per-tenant indexes.
- **Index builds become incremental.** Re-embed only documents whose content hash changed. The
  `index_key` becomes a manifest of document hashes, so one policy edit does not re-encode the corpus.
- **Governance cannot stay hand-written** in `policy_governance.json` with a thousand documents.
  Dependency families and precedence would come from document metadata (owner, topic, "supersedes"
  fields), reviewed by policy owners, with the same source-text verification of every pinned value.
- **Retrieval quality** must be re-measured. Recall@6 for BM25 is 0.845 on 12 documents (EVALUATION §6).
  More near-duplicate policies will lower it. Governed expansion and a reranker are the mitigations, and
  the retrieval benchmark is the gate.

## 8. Multi-bank tenancy: proposed design (not implemented)

The prototype is single-tenant (`tenant_id = demo-bank`). Cache keys already include the tenant. A
multi-bank design would add:

| Boundary | Design |
|---|---|
| Identity | Tenant taken from the **authenticated session** (issuer or claim), never from a request parameter. Every query and cache key is derived from it |
| Data | `tenant_id` on every row, plus row-level security in PostgreSQL. A database per tenant for banks that require it |
| Policies | A separate corpus, trust registry, governance file, rules file and index per tenant. Retrieval filters by tenant before ranking. There is no shared index |
| Models and prompts | Per-tenant provider configuration and versioned prompts. Separate keys per tenant in a secret manager |
| Limits | Per-tenant rate limits, model concurrency quotas and cost budgets |
| Audit | Traces and tickets tagged with the tenant. Admin roles scoped to one tenant |
| Operations | Per-tenant backup and restore, and per-tenant corpus deployment with an evaluation gate per tenant |
| Tests | A cross-tenant suite: tenant A's session must never retrieve, cite, cache-hit or list anything of tenant B's |

## 9. Production path (proposed)

- **Stateless API instances** behind a load balancer. Sessions already live in the database.
- **PostgreSQL** instead of SQLite, for concurrent writers and row-level security.
- **Redis** for the shared rate limiter (today it is in-process, so per instance) and, when worth it, the
  shared retrieval cache.
- **Evaluation and lab jobs on a worker queue,** not in the API process.
- **OpenTelemetry export** of the existing spans, and SLO alerts on P95, error rate and fallback rate.
- **A GPU-served or hosted model.** The CPU model's 6 s P50 is the main latency problem (known limitation 28).

## 10. Not claimed

- **No production throughput or capacity figure.** The benchmark runs in-process on a laptop with a
  simulated tool.
- **No multi-instance, Redis, PostgreSQL or tenancy behaviour has been tested.** Those sections are
  designs.
- **The live numbers come from one small local model on CPU.**
