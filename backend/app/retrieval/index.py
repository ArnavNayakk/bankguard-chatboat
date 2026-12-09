"""Offline ingestion: corpus -> chunks -> BM25 + embedding matrix, persisted as safe artifacts.

Artifacts live in var/index/<index_key>/ as vectors.npy (loaded with allow_pickle=False) and
manifest.json. index_key hashes everything that changes the vectors: corpus content+trust version,
trust registry version, chunker version and embedding model/revision/backend. A stale, partial or
corrupt artifact is detected and rebuilt, never silently used."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from app.retrieval.bm25 import BM25Index
from app.retrieval.chunker import CHUNKER_VERSION, Chunk, chunk_document
from app.retrieval.corpus import Corpus
from app.retrieval.embeddings import Embedder

log = logging.getLogger("bankguard.retrieval.index")


@dataclass
class PolicyIndex:
    chunks: list[Chunk]
    bm25: BM25Index
    vectors: np.ndarray | None  # (n_chunks, dim) L2-normalised, or None when semantic is unavailable
    index_key: str
    embedding_model: str | None
    build_info: dict = field(default_factory=dict)

    def by_id(self) -> dict[str, Chunk]:
        return {c.chunk_id: c for c in self.chunks}


def compute_index_key(corpus: Corpus, embedder: Embedder | None) -> str:
    parts = [corpus.corpus_version, corpus.registry_version, CHUNKER_VERSION,
             embedder.model_id if embedder else "no-embedder", embedder.backend if embedder else "-"]
    return "idx-" + hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def _load_artifact(folder: Path, key: str, chunks: list[Chunk], dim: int) -> np.ndarray | None:
    manifest_path, vec_path = folder / "manifest.json", folder / "vectors.npy"
    if not (manifest_path.exists() and vec_path.exists()):
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        vectors = np.load(vec_path, allow_pickle=False)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        log.warning("index artifact unreadable; rebuilding", extra={"data": {"error": str(exc)}})
        return None
    expected = [[c.chunk_id, c.content_hash] for c in chunks]
    if (manifest.get("index_key") != key or manifest.get("chunks") != expected
            or vectors.shape != (len(chunks), dim) or not np.isfinite(vectors).all()):
        log.warning("index artifact stale or corrupt; rebuilding", extra={"data": {"key": key}})
        return None
    return vectors.astype(np.float32)


def _write_artifact(folder: Path, key: str, chunks: list[Chunk], vectors: np.ndarray, model: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    tmp_vec = folder / "vectors.tmp.npy"
    np.save(tmp_vec, vectors, allow_pickle=False)
    os.replace(tmp_vec, folder / "vectors.npy")
    manifest = {"index_key": key, "embedding_model": model, "chunker_version": CHUNKER_VERSION,
                "dim": int(vectors.shape[1]), "chunks": [[c.chunk_id, c.content_hash] for c in chunks],
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    tmp_manifest = folder / "manifest.tmp.json"
    tmp_manifest.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    os.replace(tmp_manifest, folder / "manifest.json")


def build_index(corpus: Corpus, embedder: Embedder | None, index_root: Path) -> PolicyIndex:
    """Chunks EVERY document (quarantined ones too, for audit/security tests). Trust filtering is
    applied at search time, so the quarantine decision is visible and testable."""
    started = time.perf_counter()
    chunks = [c for doc_id in sorted(corpus.documents) for c in chunk_document(corpus.documents[doc_id])]
    bm25 = BM25Index([c.index_text for c in chunks])
    key = compute_index_key(corpus, embedder)
    vectors, source = None, "none"
    if embedder is not None:
        folder = index_root / key
        vectors = _load_artifact(folder, key, chunks, embedder.dim)
        source = "artifact"
        if vectors is None:
            vectors = embedder.encode([c.index_text for c in chunks])
            _write_artifact(folder, key, chunks, vectors, embedder.model_id)
            source = "built"
    info = {"chunks": len(chunks), "documents": len(corpus.documents), "vector_source": source,
            "build_ms": round((time.perf_counter() - started) * 1000, 1), "chunker_version": CHUNKER_VERSION}
    return PolicyIndex(chunks=chunks, bm25=bm25, vectors=vectors, index_key=key,
                       embedding_model=embedder.model_id if embedder else None, build_info=info)
