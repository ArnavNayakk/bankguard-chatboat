# Benchmark (live) - 2026-12-08T06:36:44+00:00

In-process measurements on one machine. Not a production capacity claim.

## Environment

| Key | Value |
|---|---|
| timestamp | 2026-12-08T06:36:44+00:00 |
| mode | live |
| platform | Windows-11-10.0.26200-SP0 |
| python | 3.12.9 |
| processor | Intel64 Family 6 Model 186 Stepping 2, GenuineIntel |
| logical_cpus | 12 |
| ram_gb | None |
| corpus_documents | 12 |
| chunks | 17 |
| account_tool_latency_ms | 400 |
| account_tool_timeout_rate | 0.0833 |
| llm_primary | openai_compat:qwen2.5:3b-instruct |
| embedding_backend | onnx |
| llm_max_concurrency | 4 |

## Retrieval

20 queries; uncached P50 3.1 ms, P95 3.6 ms; with cache (2 passes) P50 0.0 ms, P95 0.1 ms; cache hit rate 0.5 (semantic engine available: True).

## End-to-end turns

| Concurrency | Turns | Wall s | Turns/s | P50 ms | P95 ms | Max ms | Statuses | Exceptions |
|---|---|---|---|---|---|---|---|---|
| 1 | 6 | 115.55 | 0.05 | 12075.8 | 40994.1 | 40994.1 | {'completed': 6} | 0 |
| 3 | 6 | 81.1 | 0.07 | 35182.7 | 55954.8 | 55954.8 | {'completed': 4, 'degraded': 2} | 0 |

## Duplicate writes

3 concurrent copies of one turn (same client_request_id): 1 ticket(s) created, 1 distinct ticket id(s) returned, 2 replayed response(s).

## Memory

Python heap peak over 16 turns at concurrency 4 (tracemalloc, separate pass): 0.7 MB. Native memory (ONNX runtime, numpy) is not included.
