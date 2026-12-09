"""Online hybrid retrieval: BM25 top-k  +  cosine top-k  ->  Reciprocal Rank Fusion.

RRF(d) = sum over engines e where d is in e's top-k of 1 / (k + rank_e(d)),  k = 60, rank from 1.
Only ranks are fused (BM25 scores and cosine similarities are not comparable, so they are never
added). A chunk missing from an engine's list contributes 0 from that engine. Ties are broken by best
single-engine rank, then chunk_id, so ranking is fully deterministic. The RRF value is a rank
statistic, not a probability of correctness -- evidence sufficiency is decided later."""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field

import numpy as np

from app.retrieval.cache import LRUCache
from app.retrieval.chunker import Chunk
from app.retrieval.corpus import AUTHORITATIVE
from app.retrieval.embeddings import Embedder
from app.retrieval.index import PolicyIndex
from app.retrieval.text import normalize_query


@dataclass(frozen=True)
class Candidate:
    chunk: Chunk
    rank: int
    rrf_score: float
    bm25_rank: int | None
    bm25_score: float | None
    vector_rank: int | None
    vector_score: float | None

    def trace_view(self) -> dict:
        return {"chunk_id": self.chunk.chunk_id, "document_id": self.chunk.document_id, "rank": self.rank,
                "rrf": round(self.rrf_score, 6), "bm25_rank": self.bm25_rank,
                "bm25_score": None if self.bm25_score is None else round(self.bm25_score, 4),
                "vector_rank": self.vector_rank,
                "cosine": None if self.vector_score is None else round(self.vector_score, 4),
                "trust": self.chunk.trust_status}


@dataclass
class RetrievalResult:
    query: str
    candidates: list[Candidate]
    semantic_available: bool
    max_bm25: float | None
    max_cosine: float | None
    statuses: tuple[str, ...]
    config: dict
    cache_hit: bool = False
    latency_ms: float = 0.0
    notes: list[str] = field(default_factory=list)

    @property
    def document_ids(self) -> list[str]:
        seen: list[str] = []
        for c in self.candidates:
            if c.chunk.document_id not in seen:
                seen.append(c.chunk.document_id)
        return seen

    def trace_view(self) -> dict:
        return {"candidates": [c.trace_view() for c in self.candidates],
                "semantic_available": self.semantic_available,
                "max_bm25": None if self.max_bm25 is None else round(self.max_bm25, 4),
                "max_cosine": None if self.max_cosine is None else round(self.max_cosine, 4),
                "trust_filter": list(self.statuses), "config": self.config, "cache_hit": self.cache_hit,
                "notes": self.notes}


class HybridRetriever:
    def __init__(self, index: PolicyIndex, embedder: Embedder | None, *, tenant_id: str,
                 top_k_per_engine: int = 5, final_k: int = 6, rrf_k: int = 60, cache_size: int = 512) -> None:
        self.index = index
        self.embedder = embedder if index.vectors is not None else None
        self.tenant_id = tenant_id
        self.top_k_per_engine = top_k_per_engine
        self.final_k = final_k
        self.rrf_k = rrf_k
        self.result_cache = LRUCache(cache_size)
        self.embedding_cache = LRUCache(cache_size)
        self._chunk_pos = {c.chunk_id: i for i, c in enumerate(index.chunks)}

    @property
    def config(self) -> dict:
        return {"top_k_per_engine": self.top_k_per_engine, "final_k": self.final_k, "rrf_k": self.rrf_k,
                "embedding_model": self.index.embedding_model, "index_key": self.index.index_key}

    def _config_hash(self) -> str:
        return hashlib.sha256(repr(sorted(self.config.items())).encode()).hexdigest()[:12]

    def embed_query(self, normalized: str) -> np.ndarray | None:
        if self.embedder is None:
            return None
        key = (self.tenant_id, self.index.embedding_model, normalized)
        vec = self.embedding_cache.get(key)
        if vec is None:
            vec = self.embedder.encode([normalized])[0]
            self.embedding_cache.put(key, vec)
        return vec

    def search(self, query: str, *, statuses: tuple[str, ...] = (AUTHORITATIVE,),
               top_k_per_engine: int | None = None, final_k: int | None = None,
               use_cache: bool = True) -> RetrievalResult:
        started = time.perf_counter()
        k_engine = top_k_per_engine or self.top_k_per_engine
        k_final = final_k or self.final_k
        normalized = normalize_query(query)
        cfg = {**self.config, "top_k_per_engine": k_engine, "final_k": k_final}
        if not normalized:
            return RetrievalResult(query, [], self.embedder is not None, None, None, statuses, cfg,
                                   notes=["empty query"])
        cache_key = (self.tenant_id, self.index.index_key, self._config_hash(), k_engine, k_final,
                     statuses, normalized)
        if use_cache:
            cached = self.result_cache.get(cache_key)
            if cached is not None:
                return RetrievalResult(**{**cached.__dict__, "cache_hit": True,
                                          "latency_ms": round((time.perf_counter() - started) * 1000, 3)})

        allowed = {i for i, c in enumerate(self.index.chunks) if c.trust_status in statuses}
        notes: list[str] = []
        if not allowed:
            notes.append("no chunks match the trust filter")

        bm25_hits = self.index.bm25.search(normalized, k_engine, allowed)
        bm25_ranked = [(h.index, h.score) for h in bm25_hits]

        vector_ranked: list[tuple[int, float]] = []
        if self.embedder is not None and self.index.vectors is not None and allowed:
            q = self.embed_query(normalized)
            if q is None or not np.any(q):
                notes.append("query embedding is a zero vector; semantic results skipped")
            else:
                idx = np.array(sorted(allowed))
                sims = self.index.vectors[idx] @ q
                order = sorted(range(len(idx)), key=lambda j: (-float(sims[j]), int(idx[j])))[:k_engine]
                vector_ranked = [(int(idx[j]), float(sims[j])) for j in order]
        elif self.embedder is None:
            notes.append("semantic engine unavailable: BM25-only (degraded)")

        fused: dict[int, dict] = {}
        for rank, (i, score) in enumerate(bm25_ranked, start=1):
            fused.setdefault(i, {"rrf": 0.0})
            fused[i].update(rrf=fused[i]["rrf"] + 1 / (self.rrf_k + rank), bm25_rank=rank, bm25_score=score)
        for rank, (i, score) in enumerate(vector_ranked, start=1):
            fused.setdefault(i, {"rrf": 0.0})
            fused[i].update(rrf=fused[i]["rrf"] + 1 / (self.rrf_k + rank), vector_rank=rank, vector_score=score)

        def best_rank(v: dict) -> int:
            return min(v.get("bm25_rank") or 10**6, v.get("vector_rank") or 10**6)

        ordered = sorted(fused.items(),
                         key=lambda kv: (-kv[1]["rrf"], best_rank(kv[1]), self.index.chunks[kv[0]].chunk_id))
        candidates = [
            Candidate(chunk=self.index.chunks[i], rank=r, rrf_score=v["rrf"],
                      bm25_rank=v.get("bm25_rank"), bm25_score=v.get("bm25_score"),
                      vector_rank=v.get("vector_rank"), vector_score=v.get("vector_score"))
            for r, (i, v) in enumerate(ordered[:k_final], start=1)
        ]
        result = RetrievalResult(
            query=query, candidates=candidates, semantic_available=self.embedder is not None,
            max_bm25=bm25_ranked[0][1] if bm25_ranked else None,
            max_cosine=vector_ranked[0][1] if vector_ranked else None,
            statuses=statuses, config=cfg, notes=notes,
            latency_ms=round((time.perf_counter() - started) * 1000, 3),
        )
        if use_cache:
            self.result_cache.put(cache_key, result)
        return result

    def chunks_for_document(self, document_id: str) -> list[Chunk]:
        return [c for c in self.index.chunks if c.document_id == document_id]

    def chunk_containing(self, document_id: str, line_start: int, line_end: int) -> Chunk | None:
        for c in self.index.chunks:
            if c.document_id == document_id and c.line_start <= line_start and line_end <= c.line_end:
                return c
        return None
