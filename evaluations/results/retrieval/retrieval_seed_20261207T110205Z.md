# Retrieval benchmark (seed) - 20261207T110205Z

Cases: 12 (scored for recall: 10)

| Engine | Recall@1 | Recall@3 | Recall@6 |
|---|---|---|---|
| bm25 | 0.35 | 0.55 | 0.65 |
| vector | 0.45 | 0.55 | 0.55 |
| hybrid | 0.45 | 0.55 | 0.55 |

Quarantine respected for ['EV-012']: True

Hybrid misses at 6 (retrieval only, before dependency expansion):
- EV-002: missing POL-SVC-005
- EV-003: missing POL-CON-004
- EV-005: missing POL-CRD-003
- EV-006: missing POL-KYC-008
- EV-007: missing POL-SVC-005, POL-SVC-006

Out-of-scope probes (no grounding docs):
- EV-010: max cosine 0.250, max BM25 1.54

Hybrid latency (ms): {'mean': 4.19, 'max': 5.83}
Environment: `{"python": "3.12.9", "platform": "Windows-11-10.0.26200-SP0", "embedding_model": "sentence-transformers/all-MiniLM-L6-v2@1110a243", "index_key": "idx-7e3da4303a360cf4", "corpus_version": "corpus-5504f3550189", "chunks": 17}`

Retrieval-only recall. Governed dependency expansion (limit/dispute/routing) is applied after retrieval in the agent and is measured in the full evaluation run.
