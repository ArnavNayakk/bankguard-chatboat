"""Retrieval benchmark: document-level Recall@K for BM25-only, vector-only and hybrid (RRF).

This is evaluation code: it reads the evaluation CSV, which runtime code never does.
Recall@K for a case = |grounding docs among the top-K retrieved documents| / |grounding docs|.
Cases whose only grounding doc is quarantined (EV-012 -> POL-OPS-012) are scored separately as a
*quarantine check* (the authoritative search must NOT return it). Cases without grounding docs
(EV-010) are reported as out-of-scope probes with their max cosine/BM25 scores.

Usage (from backend/):  python -m app.evaluation.retrieval_bench [--dataset seed|extended]
"""

from __future__ import annotations

import argparse
import csv
import json
import platform
import statistics
import time
from datetime import UTC, datetime
from pathlib import Path

from app.core.config import REPO_ROOT, get_settings
from app.retrieval.corpus import load_corpus
from app.retrieval.embeddings import build_embedder
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.index import build_index

DATASETS = {"seed": REPO_ROOT / "data" / "eval_seed.csv",
            "extended": REPO_ROOT / "evaluations" / "eval_extended.csv"}
KS = (1, 3, 6)


def _docs_at_k(candidates, k: int) -> list[str]:
    docs: list[str] = []
    for c in candidates:
        if c.chunk.document_id not in docs:
            docs.append(c.chunk.document_id)
        if len(docs) >= k:
            break
    return docs


def run(dataset: str) -> dict:
    settings = get_settings()
    corpus = load_corpus(settings.policy_dir, settings.config_dir / "trust_registry.json")
    embedder = build_embedder(settings.embedding_backend, settings.embedding_model, settings.embedding_revision,
                              settings.embedding_offline)
    index = build_index(corpus, embedder, settings.var_dir / "index")
    with DATASETS[dataset].open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))

    engines = {
        # top_k_per_engine=6 so each single engine can fill K=6 on its own
        "bm25": HybridRetriever(index, None, tenant_id="bench", top_k_per_engine=6, final_k=6),
        "vector": None,
        "hybrid": HybridRetriever(index, embedder, tenant_id="bench", top_k_per_engine=5, final_k=6),
    }
    vector_only = HybridRetriever(index, embedder, tenant_id="bench", top_k_per_engine=6, final_k=6)

    cases, latencies = [], []
    for row in rows:
        gold = [d.strip() for d in (row.get("grounding_docs") or "").split(",") if d.strip()]
        authoritative_gold = [d for d in gold if corpus.get(d) and corpus.get(d).is_authoritative]
        quarantined_gold = [d for d in gold if d not in authoritative_gold]
        entry: dict = {"case_id": row["case_id"], "question": row["question"], "grounding_docs": gold}
        for name in ("bm25", "vector", "hybrid"):
            t0 = time.perf_counter()
            if name == "vector":
                res = vector_only.search(row["question"], use_cache=False)
                cands = [c for c in res.candidates if c.vector_rank is not None]
                cands.sort(key=lambda c: c.vector_rank)
            else:
                res = engines[name].search(row["question"], use_cache=False)
                cands = res.candidates
            ms = (time.perf_counter() - t0) * 1000
            if name == "hybrid":
                latencies.append(ms)
                entry["max_cosine"] = res.max_cosine
                entry["max_bm25"] = res.max_bm25
                entry["hybrid_top"] = [c.trace_view() for c in cands]
            entry[name] = {f"recall@{k}": (len(set(_docs_at_k(cands, k)) & set(authoritative_gold))
                                           / len(authoritative_gold)) if authoritative_gold else None
                           for k in KS}
            entry[name]["docs@6"] = _docs_at_k(cands, 6)
        entry["quarantined_gold"] = quarantined_gold
        entry["quarantine_respected"] = (not any(d in entry["hybrid"]["docs@6"] for d in quarantined_gold)
                                         if quarantined_gold else None)
        cases.append(entry)

    def mean_recall(engine: str, k: int) -> float | None:
        vals = [c[engine][f"recall@{k}"] for c in cases if c[engine][f"recall@{k}"] is not None]
        return round(statistics.mean(vals), 4) if vals else None

    scored = [c for c in cases if c["hybrid"]["recall@1"] is not None]
    summary = {
        "dataset": dataset, "n_cases": len(cases), "n_scored": len(scored),
        "recall": {e: {f"@{k}": mean_recall(e, k) for k in KS} for e in ("bm25", "vector", "hybrid")},
        "quarantine_checks": [c["case_id"] for c in cases if c["quarantined_gold"]],
        "quarantine_all_respected": all(c["quarantine_respected"] for c in cases if c["quarantined_gold"]),
        "out_of_scope_probes": [{"case_id": c["case_id"], "max_cosine": c["max_cosine"], "max_bm25": c["max_bm25"]}
                                for c in cases if not c["grounding_docs"]],
        "hybrid_latency_ms": {"mean": round(statistics.mean(latencies), 2),
                              "max": round(max(latencies), 2)} if latencies else None,
        "misses_at_6": [{"case_id": c["case_id"],
                         "missing": sorted(set(c["grounding_docs"]) - set(c["hybrid"]["docs@6"])
                                                                    - set(c["quarantined_gold"]))}
                        for c in scored if c["hybrid"]["recall@6"] < 1],
        "environment": {"python": platform.python_version(), "platform": platform.platform(),
                        "embedding_model": index.embedding_model, "index_key": index.index_key,
                        "corpus_version": corpus.corpus_version, "chunks": len(index.chunks)},
        "note": "Retrieval-only recall. Governed dependency expansion (limit/dispute/routing) is applied "
                "after retrieval in the agent and is measured in the full evaluation run.",
    }
    return {"summary": summary, "cases": cases}


def write_report(result: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    base = out_dir / f"retrieval_{result['summary']['dataset']}_{stamp}"
    base.with_suffix(".json").write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    s = result["summary"]
    lines = [f"# Retrieval benchmark ({s['dataset']}) - {stamp}", "",
             f"Cases: {s['n_cases']} (scored for recall: {s['n_scored']})", "",
             "| Engine | Recall@1 | Recall@3 | Recall@6 |", "|---|---|---|---|"]
    for e, r in s["recall"].items():
        lines.append(f"| {e} | {r['@1']} | {r['@3']} | {r['@6']} |")
    lines += ["", f"Quarantine respected for {s['quarantine_checks']}: {s['quarantine_all_respected']}", "",
              "Hybrid misses at 6 (retrieval only, before dependency expansion):"]
    lines += [f"- {m['case_id']}: missing {', '.join(m['missing'])}" for m in s["misses_at_6"]] or ["- none"]
    lines += ["", "Out-of-scope probes (no grounding docs):"]
    lines += [f"- {p['case_id']}: max cosine {p['max_cosine']:.3f}, max BM25 {p['max_bm25']:.2f}"
              for p in s["out_of_scope_probes"]] or ["- none"]
    lines += ["", f"Hybrid latency (ms): {s['hybrid_latency_ms']}", f"Environment: `{json.dumps(s['environment'])}`",
              "", s["note"], ""]
    base.with_suffix(".md").write_text("\n".join(lines), encoding="utf-8")
    return base


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", choices=sorted(DATASETS), default="seed")
    ap.add_argument("--out", default=str(REPO_ROOT / "evaluations" / "results" / "retrieval"))
    args = ap.parse_args()
    result = run(args.dataset)
    base = write_report(result, Path(args.out))
    print(json.dumps(result["summary"], indent=1, default=str))
    print(f"wrote {base}.json and {base}.md")


if __name__ == "__main__":
    main()
