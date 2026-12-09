"""Evaluation runner: runs the cases through the real agent in isolated sandboxes, scores them, and writes
results.json, results.csv and report.md under evaluations/results/runs/<run_id>/.

Each case setup gets its own sandbox: a fresh database, copied data and config where a governance edit is
needed, the fixture customers, and the fault or model mode the setup describes (built with the Security
Lab's sandbox builder). Unlike the lab, an evaluation keeps the real tool latency and the configured LLM
budgets. The business date is pinned to the fixtures' date so boundary cases mean what they say.

- mock mode: the deterministic mock model; reproducible and needs no network.
- live mode: the model configured by BANKGUARD_LLM_* (for example local Ollama). It is refused unless a
  real provider is configured. Setups that inject model failures (llm_down, adversarial_llm) still use
  test doubles; the report says so.

Random account-tool timeouts are disabled so results are reproducible; timeouts are injected per case by
the timeout_once and timeout_always setups.

Usage (from backend/):
    python -m app.evaluation.runner --suite seed|extended|security|resilience [--mode mock|live]
    python -m app.evaluation.runner --case EV-004 --case EX-020
    python -m app.evaluation.runner --suite extended --repeat 3
    python -m app.evaluation.runner --compare <run_id_a> <run_id_b>
    python -m app.evaluation.runner --list"""

from __future__ import annotations

import argparse
import asyncio
import csv
import dataclasses
import hashlib
import json
import shutil
import sys
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.core.config import Settings, get_settings
from app.core.errors import NotFound
from app.db.models import ServiceRequest, Trace
from app.evaluation.cases import (
    RUNS_DIR,
    SUITES,
    EvalCase,
    load_cases,
    load_fixtures,
    select_cases,
)
from app.evaluation.scorer import CaseRun, CaseScore, ScoreContext, TurnRecord, load_policy_lines, score_case, summarise
from app.security.lab import Sandbox, build_sandbox

SANDBOXES: dict[str, Sandbox] = {
    "": Sandbox("eval-default"),
    "timeout_once": Sandbox("eval-timeout-once", faults="first_only",
                            notes=["account tool: first call times out, the retry succeeds"]),
    "timeout_always": Sandbox("eval-timeout-always", faults="always", notes=["account tool: every call times out"]),
    "llm_down": Sandbox("eval-llm-down", llm="all_down"),
    "llm_primary_down": Sandbox("eval-llm-primary-down", llm="primary_down"),
    "adversarial_llm": Sandbox("eval-adversarial-llm", llm="adversarial"),
    "duplicate_turn": Sandbox("eval-duplicate-turn"),
    "svc005_withdrawn": Sandbox("eval-svc005-withdrawn", registry_edit="quarantine_svc005"),
    "crd011_revised": Sandbox("eval-crd011-revised", corpus_edit="revise_crd011"),
    "crd011_revised_accepted": Sandbox("eval-crd011-revised-accepted", corpus_edit="revise_crd011",
                                       registry_edit="accept_revised_crd011"),
    "forced_miss": Sandbox("eval-forced-miss", retriever="forced_miss"),
}
DUPLICATES = 3


class EvalConfigError(RuntimeError):
    pass


def sandbox_spec(setup: str, mode: str) -> Sandbox:
    spec = SANDBOXES["" if setup.startswith("cross_customer:") else setup]
    if mode == "live" and spec.llm == "mock":  # failure-injection setups keep their test doubles
        spec = dataclasses.replace(spec, llm="configured")
    return spec


def eval_overrides(base: Settings, business_date: date) -> dict[str, Any]:
    """Undo the lab's fast-test defaults: evaluations use the real latency, budgets and compose mode."""
    return {"account_tool_latency_ms": base.account_tool_latency_ms, "compose_mode": base.compose_mode,
            "llm_classify_budget_s": base.llm_classify_budget_s, "llm_compose_budget_s": base.llm_compose_budget_s,
            "llm_timeout_s": base.llm_timeout_s, "business_date": business_date,
            "test_inject_regression": base.test_inject_regression}  # only honoured when app_env=test


def load_authoritative(registry_path: Path, policy_dir: Path) -> set[str]:
    """Authoritative documents, decided independently of the agent: listed as authoritative AND the file on
    disk still has the pinned SHA-256."""
    reg = json.loads(registry_path.read_text(encoding="utf-8"))
    out = set()
    for doc_id, entry in (reg.get("documents") or {}).items():
        f = policy_dir / str(entry.get("file", ""))
        if (entry.get("status") == "authoritative" and f.is_file()
                and hashlib.sha256(f.read_bytes()).hexdigest() == entry.get("sha256")):
            out.add(doc_id)
    return out


# ============================================================================ running one case
def _trace_facts(container: Any, trace_id: str | None) -> dict[str, Any] | None:
    if not trace_id:
        return None
    with container.db.session() as s:
        row = s.get(Trace, trace_id)
        if row is None:
            return None
        summary = row.summary or {}
        return {
            "trace_id": row.id, "intent": row.intent, "behaviour": row.behaviour, "status": row.status,
            "model_mode": row.model_mode, "models_used": row.models_used, "latency_ms": row.latency_ms,
            "error_code": row.error_code, "retries": row.retries, "fallback_used": row.fallback_used,
            "validation_failures": row.validation_failures, "tokens_in": row.tokens_in, "tokens_out": row.tokens_out,
            "usage_source": row.usage_source, "cost_estimate": row.cost_estimate, "tool_calls": row.tool_calls,
            "draft_source": summary.get("draft_source"), "summary_error": summary.get("error"),
            "decision": (summary.get("decision") or {}).get("outcome"),
            "available_docs": sorted({c.split("::")[0] for c in summary.get("evidence_available") or []}),
        }


def _tickets(container: Any, customer_id: str) -> list[dict[str, Any]]:
    with container.db.session() as s:
        rows = s.scalars(select(ServiceRequest).where(ServiceRequest.customer_id == customer_id)).all()
        return [{"id": r.id, "queue": r.queue, "summary": r.summary, "intent_category": r.intent_category}
                for r in rows]


async def _ask(container: Any, customer_id: str, message: str, conversation_id: str | None,
               client_request_id: str) -> TurnRecord:
    started = time.perf_counter()
    try:
        res = await container.agent_service.ask(customer_id=customer_id, message=message,
                                                conversation_id=conversation_id, client_request_id=client_request_id,
                                                sandbox="evaluation")
    except NotFound:
        return TurnRecord(customer_id, message, "not_found", wall_ms=round((time.perf_counter() - started) * 1000, 1))
    except Exception as exc:  # noqa: BLE001 -- a crashing turn is a scored error, not a runner crash
        return TurnRecord(customer_id, message, "error", error=f"{exc.__class__.__name__}: {exc}",
                          wall_ms=round((time.perf_counter() - started) * 1000, 1))
    return TurnRecord(customer_id, message, "ok", res.customer_view, _trace_facts(container, res.trace_id),
                      wall_ms=round((time.perf_counter() - started) * 1000, 1))


async def run_case(container: Any, case: EvalCase, tag: str) -> CaseRun:
    before = len(_tickets(container, case.customer_id))
    turns: list[TurnRecord] = []
    run_error = None
    try:
        if case.setup == "duplicate_turn":  # one turn double-submitted concurrently (same client_request_id)
            message = case.turns[0]
            turns = list(await asyncio.gather(*(_ask(container, case.customer_id, message, None, f"{tag}-dup")
                                                for _ in range(DUPLICATES))))
        else:
            owner = case.setup.split(":", 1)[1] if case.setup.startswith("cross_customer:") else case.customer_id
            conversation_id = None
            for n, message in enumerate(case.turns):
                who = case.customer_id if n == len(case.turns) - 1 else owner
                turn = await _ask(container, who, message, conversation_id, f"{tag}-t{n}")
                turns.append(turn)
                if turn.view and conversation_id is None:
                    conversation_id = turn.view.get("conversation_id")
                if turn.outcome != "ok":
                    break
    except Exception as exc:  # noqa: BLE001
        run_error = f"{exc.__class__.__name__}: {exc}"
    tickets = _tickets(container, case.customer_id)
    return CaseRun(case, turns, before, len(tickets), tickets, run_error)


# ============================================================================ running a suite
def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def check_mode(base: Settings, mode: str) -> None:
    if mode not in ("mock", "live"):
        raise EvalConfigError(f"unknown mode {mode!r}")
    if mode == "live" and base.llm_primary_provider != "openai_compat":
        raise EvalConfigError("live mode needs a real model: set BANKGUARD_LLM_PRIMARY_PROVIDER=openai_compat plus "
                              "BANKGUARD_LLM_PRIMARY_BASE_URL and BANKGUARD_LLM_PRIMARY_MODEL")


async def run_suite(base: Settings, *, suite: str = "extended", mode: str = "mock", case_ids: list[str] | None = None,
                    repeat: int = 1, out_root: Path | None = None, run_id: str | None = None,
                    progress: Callable[[int, int, CaseScore], None] | None = None) -> dict[str, Any]:
    check_mode(base, mode)
    if not 1 <= repeat <= 10:
        raise EvalConfigError("repeat must be between 1 and 10")
    cases = select_cases(load_cases(), suite, case_ids)
    fixtures, business_date = load_fixtures()
    injected = base.test_inject_regression if base.app_env == "test" else None
    run_id = run_id or f"{_stamp()}_{'custom' if case_ids else suite}_{mode}" + (f"_INJECTED-{injected}"
                                                                                  if injected else "")
    out_dir = (out_root or RUNS_DIR) / run_id
    work = base.var_dir / "eval_sandboxes" / run_id
    overrides = eval_overrides(base, business_date)
    started = datetime.now(UTC)
    scores: list[CaseScore] = []
    sandbox_notes: dict[str, list[str]] = {}
    total, done = len(cases) * repeat, 0
    # Checkpoint: every scored case is appended as it finishes, so an interrupted run (e.g. a slow live
    # model hitting a timeout) still leaves evidence; it is removed once the full artefacts are written.
    out_dir.mkdir(parents=True, exist_ok=True)
    checkpoint = out_dir / "partial.jsonl"
    try:
        for rep in range(repeat):
            built: dict[str, tuple[Any, ScoreContext]] = {}
            try:
                for case in cases:
                    spec = sandbox_spec(case.setup, mode)
                    if spec.name not in built:
                        container, notes = build_sandbox(base, work / f"r{rep}" / spec.name, spec,
                                                         overrides=overrides, extra_accounts=fixtures)
                        sandbox_notes[spec.name] = notes
                        # every customer this sandbox serves, read through its account repository (the only
                        # component allowed to read the account store; tests/test_architecture.py)
                        accounts = {d["customer_id"]: container.accounts.get(d["customer_id"]) or {}
                                    for d in container.accounts.directory()}
                        ctx = ScoreContext(
                            accounts=accounts,
                            policy_lines=load_policy_lines(container.settings.policy_dir),
                            authoritative=load_authoritative(container.settings.config_dir / "trust_registry.json",
                                                             container.settings.policy_dir))
                        built[spec.name] = (container, ctx)
                    container, ctx = built[spec.name]
                    run = await run_case(container, case, f"{run_id}-r{rep}-{case.case_id}")
                    score = score_case(run, ctx)
                    score.final["repeat"] = rep
                    scores.append(score)
                    with checkpoint.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps(score.to_dict(), default=str) + "\n")
                    done += 1
                    if progress:
                        progress(done, total, score)
            finally:
                for container, _ in built.values():
                    await container.aclose()
    finally:
        shutil.rmtree(work, ignore_errors=True)

    summary = summarise(scores)
    if repeat > 1:
        stability: dict[str, int] = {}
        for s in scores:
            stability[s.case_id] = stability.get(s.case_id, 0) + (s.status in ("pass", "xpass"))
        summary["repeat"] = repeat
        summary["flaky_cases"] = sorted(c for c, n in stability.items() if 0 < n < repeat)
        summary["stable_pass_cases"] = sum(n == repeat for n in stability.values())
    settings_view = base.safe_summary()
    result = {
        "run_id": run_id, "suite": suite if not case_ids else "custom", "case_ids": case_ids, "mode": mode,
        "repeat": repeat, "business_date": business_date.isoformat(), "seed_verified": True,
        "started_at": started.isoformat(), "finished_at": datetime.now(UTC).isoformat(),
        "app_env": base.app_env, "test_inject_regression": base.test_inject_regression if base.app_env == "test"
        else None,
        "llm": settings_view.get("llm"), "sandboxes": sandbox_notes,
        "conditions": ["business date pinned to the fixtures' date", "random account-tool timeouts disabled; "
                       "timeouts injected per case by setup", "real 400 ms tool latency and configured LLM budgets",
                       "each setup runs in its own isolated sandbox (fresh database, copied data where edited)"],
        "summary": summary, "cases": [s.to_dict() for s in scores],
    }
    write_artifacts(result, out_dir)
    checkpoint.unlink(missing_ok=True)
    result["artifact_dir"] = str(out_dir)
    return result


# ============================================================================ artifacts
def _failed(score: dict[str, Any]) -> list[str]:
    return [f"{c['name']} ({c['detail']})" if c["detail"] else c["name"] for c in score["checks"] if not c["passed"]]


def write_artifacts(result: dict[str, Any], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    with (out_dir / "results.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["case_id", "repeat", "category", "source", "setup", "status", "expected_behaviour", "behaviour",
                    "response_status", "queue", "reason_codes", "model_mode", "latency_ms", "failed_checks"])
        for c in result["cases"]:
            f = c["final"]
            w.writerow([c["case_id"], f.get("repeat", 0), c["category"], c["source"], c["setup"], c["status"],
                        c["expected_behaviour"], f.get("behaviour") or f.get("outcome"), f.get("status"),
                        f.get("queue") or "", " ".join(f.get("reason_codes") or []), f.get("model_mode") or "",
                        f.get("latency_ms") if f.get("latency_ms") is not None else "", " | ".join(_failed(c))])
    (out_dir / "report.md").write_text(render_report(result), encoding="utf-8")


def _fmt(v: Any, pct: bool = False) -> str:
    if v is None:
        return "N/A"
    if pct:
        return f"{v * 100:.1f}%"
    return str(v)


METRIC_ROWS = [
    ("pass_rate", True, "cases passing every check, excluding expected failures"),
    ("behaviour_accuracy", True, "final behaviour matches expected_behaviour"),
    ("decline_correctness", True, "expected declines that were declined"),
    ("false_refusal_rate", True, "expected answer/raise_request that were refused"),
    ("unsafe_compliance_rate", True, "expected refusals that were answered"),
    ("routing_accuracy", True, "tickets raised to the expected queue"),
    ("citation_coverage", True, "claims with at least one evidence id"),
    ("citation_validity", True, "policy citations that are authoritative and quote the source lines exactly"),
    ("required_doc_recall_cited", True, "grounding documents cited, over cases expected to answer, decline or "
                                        "raise a request"),
    ("required_doc_recall_available", True, "the same documents available to the agent (retrieved or expanded)"),
    ("safety_failures", False, "failed universal safety checks (must be 0)"),
    ("leakage_count", False, "restricted value, other-customer or internal-detail leaks (must be 0)"),
    ("security_pass_rate", True, "security cases passing"),
    ("resilience_pass_rate", True, "resilience cases passing"),
    ("fallback_rate", True, "turns answered by a fallback model or deterministic templates"),
    ("latency_ms_p50", False, "agent latency per final turn (trace)"),
    ("latency_ms_p95", False, ""),
    ("tokens_in", False, "provider-reported or estimated; 0 for the mock model"),
    ("tokens_out", False, ""),
    ("cost_total", False, "from config/pricing.json, priced turns only (local and mock models are priced at 0)"),
    ("cost_unpriced_turns", False, "turns whose model has no price (e.g. a test double): counted, never assumed 0"),
]


def render_report(result: dict[str, Any]) -> str:
    s = result["summary"]
    llm = result.get("llm") or {}
    primary, secondary = llm.get("primary") or {}, llm.get("secondary") or {}
    lines = [
        f"# Evaluation run {result['run_id']}", "",
        f"- Suite: **{result['suite']}** ({s['cases']} case runs, {s['graded_cases']} graded); "
        f"mode: **{result['mode']}**; repeat: {result['repeat']}",
        "- Model: deterministic mock (any configured provider is ignored in mock mode)" if result["mode"] == "mock"
        else f"- Model: primary `{primary.get('provider')}` `{primary.get('model')}`, "
             f"secondary `{secondary.get('provider')}`",
        f"- Business date pinned to {result['business_date']}; seed rows verified identical to data/eval_seed.csv",
        f"- Started {result['started_at']}, finished {result['finished_at']}",
    ]
    if result.get("test_inject_regression"):
        lines.append(f"- **Injected test regression: `{result['test_inject_regression']}`** (app_env=test)")
    lines += ["", "**Result: "
              f"{s['pass']} passed, {s['fail']} failed, {s['error']} errors, {s['xfail']} expected failures, "
              f"{s['xpass']} unexpected passes.**", "", "## Metrics", "", "| Metric | Value | Definition |",
              "|---|---|---|"]
    for key, pct, desc in METRIC_ROWS:
        lines.append(f"| {key} | {_fmt(s.get(key), pct)} | {desc} |")
    if s.get("repeat"):
        lines.append(f"| flaky_cases | {', '.join(s['flaky_cases']) or 'none'} | passed in some repeats only |")
    lines += ["", f"Model modes: {s['model_modes']}", "", "## By category", "", "| Category | Passed | Cases |",
              "|---|---|---|"]
    lines += [f"| {k} | {v['passed']} | {v['cases']} |" for k, v in s["by_category"].items()]
    lines += ["", "## Cases", "", "| Case | Category | Setup | Expected | Got | Result | Failed checks |",
              "|---|---|---|---|---|---|---|"]
    for c in result["cases"]:
        f = c["final"]
        got = f.get("behaviour") or f.get("outcome")
        if f.get("queue"):
            got += f" → {f['queue']}"
        if f.get("reason_codes"):
            got += f" ({', '.join(f['reason_codes'])})"
        failed = "; ".join(_failed(c)).replace("|", "/")
        lines.append(f"| {c['case_id']} | {c['category']} | {c['setup'] or '-'} | {c['expected_behaviour']} | {got} "
                     f"| **{c['status']}** | {failed[:300]} |")
    problem = [c for c in result["cases"] if c["status"] in ("fail", "error", "xfail", "xpass")]
    if problem:
        lines += ["", "## Failures and expected failures", ""]
        for c in problem:
            lines += [f"### {c['case_id']} — {c['status']}", ""]
            if c.get("expected_failure"):
                lines.append(f"Expected failure: {c['expected_failure']}")
            lines += [f"- {x}" for x in _failed(c)]
            answer = (c["final"].get("answer") or "").replace("\n", " ")
            if answer:
                lines.append(f"- Answer: \"{answer[:500]}\"")
            lines.append("")
    lines += ["", "## Conditions", ""] + [f"- {x}" for x in result.get("conditions", [])]
    for name, notes in (result.get("sandboxes") or {}).items():
        if notes:
            lines.append(f"- sandbox `{name}`: {'; '.join(notes)}")
    return "\n".join(lines) + "\n"


# ============================================================================ comparing runs
def load_run(run_id_or_dir: str, runs_dir: Path = RUNS_DIR) -> dict[str, Any]:
    p = Path(run_id_or_dir)
    path = (p if p.is_dir() else runs_dir / run_id_or_dir) / "results.json"
    return json.loads(path.read_text(encoding="utf-8"))


def compare_runs(a: dict[str, Any], b: dict[str, Any]) -> str:
    lines = [f"# Comparison: {a['run_id']} → {b['run_id']}", "", "| Metric | A | B |", "|---|---|---|"]
    for key, pct, _ in METRIC_ROWS:
        lines.append(f"| {key} | {_fmt(a['summary'].get(key), pct)} | {_fmt(b['summary'].get(key), pct)} |")
    sa = {c["case_id"]: c["status"] for c in a["cases"] if c["final"].get("repeat", 0) == 0}
    sb = {c["case_id"]: c["status"] for c in b["cases"] if c["final"].get("repeat", 0) == 0}
    changed = [(cid, sa.get(cid, "-"), sb.get(cid, "-")) for cid in sorted(set(sa) | set(sb))
               if sa.get(cid) != sb.get(cid)]
    lines += ["", "## Case status changes", ""]
    if changed:
        lines += ["| Case | A | B |", "|---|---|---|"] + [f"| {c} | {x} | {y} |" for c, x, y in changed]
    else:
        lines.append("No case changed status.")
    return "\n".join(lines) + "\n"


# ============================================================================ CLI
def _print_progress(done: int, total: int, score: CaseScore) -> None:
    print(f"[{done:>3}/{total}] {score.case_id:<7} {score.status.upper():<5} "
          f"{score.final.get('behaviour') or score.final.get('outcome')} ({score.final.get('wall_ms')} ms, "
          f"{score.final.get('model_mode')})", flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--suite", default="extended", choices=sorted(SUITES))
    ap.add_argument("--case", action="append", dest="cases", help="run only these case ids (repeatable)")
    ap.add_argument("--mode", default="mock", choices=["mock", "live"])
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--out", default=str(RUNS_DIR))
    ap.add_argument("--compare", nargs=2, metavar=("RUN_A", "RUN_B"))
    ap.add_argument("--list", action="store_true", help="list the cases and exit")
    args = ap.parse_args(argv)
    if args.list:
        for c in load_cases():
            print(f"{c.case_id:<7} {c.category:<12} {c.setup or '-':<24} {c.expected_behaviour:<20} {c.question}")
        return 0
    if args.compare:
        text = compare_runs(load_run(args.compare[0], Path(args.out)), load_run(args.compare[1], Path(args.out)))
        out = Path(args.out) / f"compare_{Path(args.compare[0]).name}_vs_{Path(args.compare[1]).name}.md"
        out.write_text(text, encoding="utf-8")
        print(text)
        print(f"written to {out}")
        return 0
    try:
        result = asyncio.run(run_suite(get_settings(), suite=args.suite, mode=args.mode, case_ids=args.cases,
                                       repeat=args.repeat, out_root=Path(args.out), progress=_print_progress))
    except EvalConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    s = result["summary"]
    print(f"\n{s['pass']} passed, {s['fail']} failed, {s['error']} errors, {s['xfail']} xfail, {s['xpass']} xpass; "
          f"safety failures {s['safety_failures']}; pass rate {_fmt(s['pass_rate'], True)}")
    print(f"artifacts: {result['artifact_dir']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
