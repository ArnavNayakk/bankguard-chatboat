# Benchmark (mock) - 2026-12-08T06:33:19+00:00

In-process measurements on one machine. Not a production capacity claim.

## Environment

| Key | Value |
|---|---|
| timestamp | 2026-12-08T06:33:19+00:00 |
| mode | mock |
| platform | Windows-11-10.0.26200-SP0 |
| python | 3.12.9 |
| processor | Intel64 Family 6 Model 186 Stepping 2, GenuineIntel |
| logical_cpus | 12 |
| ram_gb | None |
| corpus_documents | 12 |
| chunks | 17 |
| account_tool_latency_ms | 400 |
| account_tool_timeout_rate | 0.0833 |
| llm_primary | mock (deterministic, no model call) |
| embedding_backend | onnx |
| llm_max_concurrency | 4 |

## Retrieval

20 queries; uncached P50 3.4 ms, P95 4.5 ms; with cache (5 passes) P50 0.0 ms, P95 0.1 ms; cache hit rate 0.8 (semantic engine available: True).

## End-to-end turns

| Concurrency | Turns | Wall s | Turns/s | P50 ms | P95 ms | Max ms | Statuses | Exceptions |
|---|---|---|---|---|---|---|---|---|
| 1 | 48 | 22.32 | 2.15 | 483.1 | 879.6 | 984.5 | {'completed': 48} | 0 |
| 4 | 48 | 6.12 | 7.84 | 499.5 | 983.7 | 1042.4 | {'completed': 48} | 0 |
| 16 | 48 | 6.24 | 7.69 | 1351.7 | 3040.2 | 3850.5 | {'completed': 46, 'degraded': 2} | 0 |

## Duplicate writes

10 concurrent copies of one turn (same client_request_id): 1 ticket(s) created, 1 distinct ticket id(s) returned, 9 replayed response(s).

## Memory

Python heap peak during the turn benchmark (tracemalloc): 1.7 MB. Native memory (ONNX runtime, numpy) is not included.
