"""Okapi BM25 (k1=1.5, b=0.75) implemented directly so every line can be explained.

score(D, Q) = sum_{t in Q} IDF(t) * tf(t,D) * (k1 + 1) / (tf(t,D) + k1 * (1 - b + b * |D| / avgdl))
IDF(t)      = ln( (N - df(t) + 0.5) / (df(t) + 0.5) + 1 )      (Lucene's non-negative variant)"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

from app.retrieval.text import tokenize


@dataclass(frozen=True)
class BM25Hit:
    index: int
    score: float


class BM25Index:
    def __init__(self, texts: list[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.doc_tfs: list[Counter[str]] = [Counter(tokenize(t)) for t in texts]
        self.doc_lens = [sum(tf.values()) for tf in self.doc_tfs]
        self.n_docs = len(texts)
        self.avgdl = (sum(self.doc_lens) / self.n_docs) if self.n_docs else 0.0
        df: Counter[str] = Counter()
        for tf in self.doc_tfs:
            df.update(tf.keys())
        self.idf = {t: math.log((self.n_docs - n + 0.5) / (n + 0.5) + 1.0) for t, n in df.items()}

    def score(self, query: str) -> list[float]:
        terms = set(tokenize(query))
        scores = [0.0] * self.n_docs
        if not terms or not self.n_docs:
            return scores
        for i, tf in enumerate(self.doc_tfs):
            norm = self.k1 * (1 - self.b + self.b * self.doc_lens[i] / self.avgdl) if self.avgdl else self.k1
            s = 0.0
            for t in terms:
                f = tf.get(t, 0)
                if f:
                    s += self.idf[t] * f * (self.k1 + 1) / (f + norm)
            scores[i] = s
        return scores

    def search(self, query: str, top_k: int, allowed: set[int] | None = None) -> list[BM25Hit]:
        """Top-k positive-scoring documents; ties broken by index (stable, deterministic)."""
        scored = [(s, i) for i, s in enumerate(self.score(query)) if s > 0 and (allowed is None or i in allowed)]
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [BM25Hit(index=i, score=s) for s, i in scored[:top_k]]
