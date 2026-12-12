"""Evaluation release gate. Exit code 0 = pass, 1 = a threshold failed, 2 = could not run.

Thresholds live in evaluations/gate_thresholds.json. The gate either evaluates an existing run or runs the
configured suite first.

Usage (from backend/):
    python -m app.evaluation.gate                        # run the gating suite (extended, mock), then gate it
    python -m app.evaluation.gate --run <run_id|dir>     # gate an existing run
    python -m app.evaluation.gate --suite seed           # gate a different suite

Proving the gate works: a test-only regression appends the customer's internal score to every answer.
It is honoured only when app_env=test:
    BANKGUARD_APP_ENV=test BANKGUARD_TEST_INJECT_REGRESSION=privacy_leak python -m app.evaluation.gate --suite seed
fails with leakage and safety failures (and passes again without the variable)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.evaluation.cases import EVAL_DIR, RUNS_DIR
from app.evaluation.runner import EvalConfigError, load_run, run_suite

THRESHOLDS = EVAL_DIR / "gate_thresholds.json"


def load_thresholds(path: Path = THRESHOLDS) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def evaluate_gate(summary: dict[str, Any], thresholds: dict[str, Any]) -> dict[str, Any]:
    rows = []
    for metric, rule in thresholds["thresholds"].items():
        value = summary.get(metric)
        if value is None:
            rows.append({"metric": metric, "value": None, "rule": rule, "status": "n/a"})
            continue
        ok = ("max" not in rule or value <= rule["max"]) and ("min" not in rule or value >= rule["min"])
        rows.append({"metric": metric, "value": value, "rule": {k: v for k, v in rule.items() if k != "why"},
                     "why": rule.get("why", ""), "status": "pass" if ok else "fail"})
    failed = [r for r in rows if r["status"] == "fail"]
    warnings = []
    if summary.get("xpass"):
        warnings.append(f"{summary['xpass']} expected failure(s) now pass: update the case and KNOWN_LIMITATIONS")
    return {"passed": not failed, "failed": [r["metric"] for r in failed], "checks": rows, "warnings": warnings,
            "safety_failed_cases": summary.get("safety_failed_cases", []), "leakage": summary.get("leakage", []),
            "failed_cases": summary.get("failed_cases", [])}


def render_gate(run: dict[str, Any], gate: dict[str, Any]) -> str:
    injected = run.get("test_inject_regression")
    lines = [f"# Evaluation gate: {'PASSED' if gate['passed'] else 'FAILED'}", "",
             f"Run `{run['run_id']}` (suite {run['suite']}, mode {run['mode']})"
             + (f"; injected regression `{injected}`" if injected else ""),
             "", "| Metric | Value | Threshold | Status |", "|---|---|---|---|"]
    for r in gate["checks"]:
        rule = ", ".join(f"{k} {v}" for k, v in r["rule"].items() if k != "why")
        lines.append(f"| {r['metric']} | {'N/A' if r['value'] is None else r['value']} | {rule} | {r['status']} |")
    if gate["failed_cases"]:
        lines += ["", f"Failed cases: {', '.join(gate['failed_cases'])}"]
    if gate["leakage"]:
        lines += ["", "Leaks:"] + [f"- {x}" for x in gate["leakage"][:30]]
    lines += [f"- warning: {w}" for w in gate["warnings"]]
    return "\n".join(lines) + "\n"


def write_gate(run: dict[str, Any], run_dir: Path, thresholds: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Hold a finished run against the thresholds and store gate.json + gate.md next to its results.
    Used by this CLI and by runs started from the admin API, so every run is gated the same way."""
    gate = evaluate_gate(run["summary"], thresholds)
    (run_dir / "gate.json").write_text(json.dumps(gate, indent=2, default=str), encoding="utf-8")
    text = render_gate(run, gate)
    (run_dir / "gate.md").write_text(text, encoding="utf-8")
    return gate, text


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Evaluation release gate")
    ap.add_argument("--run", help="gate an existing run (id under the runs dir, or a directory)")
    ap.add_argument("--suite", help="suite to run (default: the thresholds file's suite)")
    ap.add_argument("--mode", choices=["mock", "live"], help="default: the thresholds file's mode")
    ap.add_argument("--thresholds", default=str(THRESHOLDS))
    ap.add_argument("--out", default=str(RUNS_DIR))
    args = ap.parse_args(argv)
    thresholds = load_thresholds(Path(args.thresholds))
    try:
        if args.run:
            run = load_run(args.run, Path(args.out))
            run_dir = Path(args.run) if Path(args.run).is_dir() else Path(args.out) / args.run
        else:
            run = asyncio.run(run_suite(get_settings(), suite=args.suite or thresholds["suite"],
                                        mode=args.mode or thresholds["mode"], out_root=Path(args.out)))
            run_dir = Path(run["artifact_dir"])
    except (EvalConfigError, OSError, ValueError) as exc:
        print(f"gate could not run: {exc}", file=sys.stderr)
        return 2
    gate, text = write_gate(run, run_dir, thresholds)
    print(text)
    return 0 if gate["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
