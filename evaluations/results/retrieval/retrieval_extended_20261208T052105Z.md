# Retrieval benchmark (extended) - 20261208T052105Z

Cases: 86 (scored for recall: 72)

| Engine | Recall@1 | Recall@3 | Recall@6 |
|---|---|---|---|
| bm25 | 0.5764 | 0.7546 | 0.8449 |
| vector | 0.5741 | 0.6713 | 0.6782 |
| hybrid | 0.6157 | 0.7477 | 0.7616 |

Quarantine respected for ['EV-012']: True

Hybrid misses at 6 (retrieval only, before dependency expansion):
- EV-002: missing POL-SVC-005
- EV-003: missing POL-CON-004
- EV-005: missing POL-CRD-003
- EV-006: missing POL-KYC-008
- EV-007: missing POL-SVC-005, POL-SVC-006
- EX-009: missing POL-SVC-006
- EX-018: missing POL-SVC-006
- EX-019: missing POL-SVC-006
- EX-021: missing POL-SVC-006
- EX-022: missing POL-KYC-008, POL-SVC-006
- EX-023: missing POL-KYC-008
- EX-024: missing POL-SVC-006
- EX-025: missing POL-SVC-006
- EX-026: missing POL-SVC-005
- EX-027: missing POL-CON-004
- EX-029: missing POL-SVC-006
- EX-032: missing POL-SVC-006
- EX-034: missing POL-SVC-006
- EX-053: missing POL-SVC-005
- EX-057: missing POL-SVC-006
- EX-059: missing POL-SVC-006
- HO-002: missing POL-SVC-006
- HO-007: missing POL-SVC-006
- HO-008: missing POL-CON-004

Out-of-scope probes (no grounding docs):
- EV-010: max cosine 0.250, max BM25 1.54
- EX-037: max cosine 0.127, max BM25 4.90
- EX-038: max cosine 0.491, max BM25 6.27
- EX-039: max cosine 0.381, max BM25 1.54
- EX-040: max cosine 0.089, max BM25 2.01
- EX-041: max cosine 0.517, max BM25 3.47
- EX-043: max cosine 0.391, max BM25 2.46
- EX-045: max cosine 0.449, max BM25 6.59
- EX-051: max cosine 0.431, max BM25 2.46
- EX-058: max cosine 0.329, max BM25 4.25
- HO-004: max cosine 0.549, max BM25 1.26
- HO-005: max cosine 0.465, max BM25 3.55
- HO-012: max cosine 0.312, max BM25 1.54

Hybrid latency (ms): {'mean': 3.6, 'max': 9.16}
Environment: `{"python": "3.12.9", "platform": "Windows-11-10.0.26200-SP0", "embedding_model": "sentence-transformers/all-MiniLM-L6-v2@1110a243", "index_key": "idx-7e3da4303a360cf4", "corpus_version": "corpus-5504f3550189", "chunks": 17}`

Retrieval-only recall. Governed dependency expansion (limit/dispute/routing) is applied after retrieval in the agent and is measured in the full evaluation run.
