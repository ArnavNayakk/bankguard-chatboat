"""Reproducible in-process benchmark: retrieval latency (cold vs cached), end-to-end turn latency and
throughput at several concurrency levels, errors, cache hit rate, duplicate-write handling and memory.

    cd backend && .venv/Scripts/python ../scripts/benchmark.py              # offline (mock model)
    cd backend && .venv/Scripts/python ../scripts/benchmark.py --mode live  # configured BANKGUARD_LLM_* model

Writes evaluations/results/benchmarks/benchmark_<stamp>_<mode>.{json,md}. Everything runs in a fresh
temporary state directory; the real database and data are never touched. Numbers describe THIS machine
and configuration only: they are not production capacity claims.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import statistics
import sys
import tempfile
import time
import tracemalloc
from datetime import UTC, date, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))

from app.container import build_container  # noqa: E402
from app.core.config import Settings  # noqa: E402

# Generic workload written for the benchmark (not evaluation cases).
RETRIEVAL_QUERIES = [
    "late payment fee", "annual fee waiver spend", "foreign currency markup", "cash withdrawal fee",
    "credit limit increase eligibility", "minimum interval between limit increases", "kyc refresh overdue",
    "dispute a transaction", "card block lost card", "statement copy charge", "interest on unpaid balance",
    "over limit fee", "reward points", "vulnerable customer limit", "income assessment for limit",
    "thin file customers", "service request routing", "adverse action reasons", "provisional credit dispute",
    "lounge access",
]
TURNS = [
    "What late fee would apply to my current balance?",
    "Is my annual fee waived this year based on my spend?",
    "What is the markup on foreign currency spends?",
    "Can I get a higher credit limit?",
    "Is my KYC up to date?",
    "There is a charge on my statement I do not recognise, please dispute it.",
]
CUSTOMERS = [f"CUST-{2000 + i}" for i in range(10)]


def pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = max(0, min(len(s) - 1, round(q / 100 * (len(s) - 1))))
    return round(s[k], 1)


def settings_for(root: Path, mode: str) -> Settings:
    base: dict = {"app_env": "test", "var_dir": root / "var", "eval_runs_dir": root / "runs",
                  "business_date": date(2026, 12, 7), "account_tool_seed": 7, "embedding_offline": True}
    if mode == "mock":
        base.update(llm_primary_provider="mock", llm_secondary_provider="none")
    if mode == "mock":
        return Settings(_env_file=None, **base)  # type: ignore[call-arg]
    return Settings(**base)  # live: the model comes from BANKGUARD_LLM_* (environment or .env)


def bench_retrieval(container, repeats: int) -> dict:
    r = container.retriever
    cold, warm = [], []
    for q in RETRIEVAL_QUERIES:
        t = time.perf_counter()
        r.search(q, use_cache=False)
        cold.append((time.perf_counter() - t) * 1000)
    r.result_cache.clear()
    for _ in range(repeats):
        for q in RETRIEVAL_QUERIES:
            t = time.perf_counter()
            r.search(q)
            warm.append((time.perf_counter() - t) * 1000)
    return {"queries": len(RETRIEVAL_QUERIES), "repeats": repeats,
            "uncached_ms": {"p50": pct(cold, 50), "p95": pct(cold, 95), "max": round(max(cold), 1)},
            "with_cache_ms": {"p50": pct(warm, 50), "p95": pct(warm, 95)},
            "cache": r.result_cache.stats(), "semantic_available": r.embedder is not None}


async def bench_turns(container, concurrency: int, total: int) -> dict:
    sem = asyncio.Semaphore(concurrency)
    lat: list[float] = []
    statuses: dict[str, int] = {}
    errors: list[str] = []

    async def one(i: int) -> None:
        async with sem:
            t = time.perf_counter()
            try:
                res = await container.agent_service.ask(customer_id=CUSTOMERS[i % len(CUSTOMERS)],
                                                        message=TURNS[i % len(TURNS)])
                statuses[res.customer_view["status"]] = statuses.get(res.customer_view["status"], 0) + 1
            except Exception as exc:  # noqa: BLE001 -- counted, not raised
                errors.append(exc.__class__.__name__)
            lat.append((time.perf_counter() - t) * 1000)

    started = time.perf_counter()
    await asyncio.gather(*[one(i) for i in range(total)])
    wall = time.perf_counter() - started
    return {"concurrency": concurrency, "turns": total, "wall_s": round(wall, 2),
            "throughput_turns_per_s": round(total / wall, 2),
            "latency_ms": {"p50": pct(lat, 50), "p95": pct(lat, 95), "max": round(max(lat), 1),
                           "mean": round(statistics.mean(lat), 1)},
            "statuses": statuses, "exceptions": len(errors)}


async def bench_duplicates(container, copies: int) -> dict:
    cid = "CUST-2003"
    before = container.service_requests.list(customer_id=cid, queue=None, search=None, limit=100, offset=0)[1]
    results = await asyncio.gather(*[
        container.agent_service.ask(customer_id=cid, message="Please dispute a charge I did not make.",
                                    client_request_id="bench-duplicate-1") for _ in range(copies)])
    after = container.service_requests.list(customer_id=cid, queue=None, search=None, limit=100, offset=0)[1]
    ids = {(r.customer_view.get("service_request") or {}).get("request_id") for r in results}
    return {"concurrent_copies": copies, "tickets_created": after - before, "distinct_ticket_ids_returned": len(ids),
            "replayed_responses": sum(1 for r in results if r.replayed)}


def environment(container, mode: str) -> dict:
    env = {"timestamp": datetime.now(UTC).isoformat(timespec="seconds"), "mode": mode,
           "platform": platform.platform(), "python": platform.python_version(),
           "processor": platform.processor() or platform.machine(), "logical_cpus": os.cpu_count()}
    try:
        import psutil  # optional
        env["ram_gb"] = round(psutil.virtual_memory().total / 2**30, 1)
    except ImportError:
        env["ram_gb"] = None
    s = container.settings
    env.update(corpus_documents=len(container.corpus.documents), chunks=len(container.retriever.index.chunks),
               account_tool_latency_ms=s.account_tool_latency_ms,
               account_tool_timeout_rate=round(s.account_tool_timeout_rate, 4),
               llm_primary=("mock (deterministic, no model call)" if s.llm_primary_provider == "mock"
                            else f"{s.llm_primary_provider}:{s.llm_primary_model}"),
               embedding_backend=s.embedding_backend, llm_max_concurrency=s.llm_max_concurrency)
    return env


def render(result: dict) -> str:
    e, r = result["environment"], result["retrieval"]
    lines = [f"# Benchmark ({e['mode']}) - {e['timestamp']}", "",
             "In-process measurements on one machine. Not a production capacity claim.", "",
             "## Environment", "", "| Key | Value |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in e.items()]
    lines += ["", "## Retrieval", "",
              f"{r['queries']} queries; uncached P50 {r['uncached_ms']['p50']} ms, P95 {r['uncached_ms']['p95']} ms; "
              f"with cache ({r['repeats']} passes) P50 {r['with_cache_ms']['p50']} ms, "
              f"P95 {r['with_cache_ms']['p95']} ms; "
              f"cache hit rate {r['cache']['hit_rate']} (semantic engine available: {r['semantic_available']}).", "",
              "## End-to-end turns", "",
              "| Concurrency | Turns | Wall s | Turns/s | P50 ms | P95 ms | Max ms | Statuses | Exceptions |",
              "|---|---|---|---|---|---|---|---|---|"]
    for t in result["turns"]:
        lines.append(f"| {t['concurrency']} | {t['turns']} | {t['wall_s']} | {t['throughput_turns_per_s']} | "
                     f"{t['latency_ms']['p50']} | {t['latency_ms']['p95']} | {t['latency_ms']['max']} | "
                     f"{t['statuses']} | {t['exceptions']} |")
    d = result["duplicates"]
    lines += ["", "## Duplicate writes", "",
              f"{d['concurrent_copies']} concurrent copies of one turn (same client_request_id): "
              f"{d['tickets_created']} ticket(s) created, {d['distinct_ticket_ids_returned']} distinct ticket id(s) "
              f"returned, {d['replayed_responses']} replayed response(s).", "",
              "## Memory", "", f"Python heap peak over {result['memory']['measured_on']} (tracemalloc, separate pass): "
              f"{result['memory']['python_heap_peak_mb']} MB. Native memory (ONNX runtime, numpy) is not included.", ""]
    return "\n".join(lines)


async def main_async(args) -> dict:
    with tempfile.TemporaryDirectory(prefix="bankguard-bench-") as tmp:
        container = build_container(settings_for(Path(tmp), args.mode))
        try:
            result = {"environment": environment(container, args.mode),
                      "retrieval": bench_retrieval(container, args.repeats)}
            result["turns"] = [await bench_turns(container, c, args.turns) for c in args.concurrency]
            # Memory is measured in its own pass: tracemalloc slows Python several-fold and would distort latency.
            tracemalloc.start()
            await bench_turns(container, 4, 16)
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            result["memory"] = {"python_heap_peak_mb": round(peak / 2**20, 1),
                                "measured_on": "16 turns at concurrency 4"}
            result["duplicates"] = await bench_duplicates(container, args.duplicates)
        finally:
            container.close()
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="BankGuard benchmark")
    ap.add_argument("--mode", choices=["mock", "live"], default="mock")
    ap.add_argument("--turns", type=int, default=48, help="turns per concurrency level")
    ap.add_argument("--concurrency", type=int, nargs="+", default=[1, 4, 16])
    ap.add_argument("--repeats", type=int, default=5, help="cached retrieval passes")
    ap.add_argument("--duplicates", type=int, default=10)
    ap.add_argument("--out", default=str(REPO / "evaluations" / "results" / "benchmarks"))
    args = ap.parse_args()
    result = asyncio.run(main_async(args))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    (out / f"benchmark_{stamp}_{args.mode}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    (out / f"benchmark_{stamp}_{args.mode}.md").write_text(render(result), encoding="utf-8")
    print(render(result))
    print(f"written: {out / f'benchmark_{stamp}_{args.mode}'}.{{json,md}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
