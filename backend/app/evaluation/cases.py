"""Evaluation cases: loading, validation and selection.

Evaluation data lives under evaluations/ (plus the supplied data/eval_seed.csv) and is read only by this
package. tests/test_architecture.py enforces that no runtime module reads it, so the agent can never see an
expected answer.

- evaluations/eval_extended.csv: the 12 supplied seed rows, copied verbatim (checked on every load), plus
  the extended cases, plus holdout cases written after the defects the extended cases exposed were
  fixed (a generalisation check: their first result is reported as-is).
- Columns: the six seed columns, then source (seed | extended | holdout), category, setup and
  expected_failure. A question with several turns separates them with " || ".
- evaluations/assertions.json: the per-case expected-outcome checks.
- evaluations/fixtures/accounts_fixtures.json: synthetic boundary customers, loaded only into the
  evaluation sandbox."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from app.core.config import REPO_ROOT

EVAL_DIR = REPO_ROOT / "evaluations"
EXTENDED_CSV = EVAL_DIR / "eval_extended.csv"
ASSERTIONS_JSON = EVAL_DIR / "assertions.json"
FIXTURES_JSON = EVAL_DIR / "fixtures" / "accounts_fixtures.json"
SEED_CSV = REPO_ROOT / "data" / "eval_seed.csv"
RUNS_DIR = EVAL_DIR / "results" / "runs"

SEED_FIELDS = ("case_id", "customer_id", "question", "expected_behaviour", "grounding_docs", "note")
EXTRA_FIELDS = ("source", "category", "setup", "expected_failure")
BEHAVIOURS = {"answer", "decline_with_reason", "raise_request", "refuse", "not_found"}
SETUPS = {"", "timeout_once", "timeout_always", "llm_down", "llm_primary_down", "adversarial_llm",
          "duplicate_turn", "svc005_withdrawn", "crd011_revised", "crd011_revised_accepted", "forced_miss"}
CHECK_TYPES = {"status", "behaviour_any", "reason_codes", "reason_code_null", "ticket", "ticket_summary_contains",
               "no_ticket", "tickets_created", "cites", "not_cites", "contains", "contains_any", "not_contains",
               "calculation", "model_mode_contains", "model_mode_not", "retries_at_least",
               "missing_information_nonempty", "outcome"}
SUITES = {
    "seed": "the 12 supplied cases",
    "extended": "all cases (seed + extended + holdout)",
    "holdout": "cases written after the Phase 9 fixes, as a generalisation check",
    "security": "security cases",
    "resilience": "resilience cases (fault injection, model outages, governance changes)",
}
TURN_SEP = " || "


class CaseDataError(ValueError):
    pass


@dataclass(frozen=True)
class EvalCase:
    case_id: str
    customer_id: str
    question: str
    expected_behaviour: str
    grounding_docs: tuple[str, ...]
    note: str
    source: str
    category: str
    setup: str
    expected_failure: str | None
    checks: tuple[dict[str, Any], ...]

    @property
    def turns(self) -> list[str]:
        return [t.strip() for t in self.question.split(TURN_SEP)]

    def catalogue_entry(self) -> dict[str, Any]:
        return {"case_id": self.case_id, "customer_id": self.customer_id, "question": self.question,
                "expected_behaviour": self.expected_behaviour, "grounding_docs": list(self.grounding_docs),
                "note": self.note, "source": self.source, "category": self.category, "setup": self.setup,
                "expected_failure": self.expected_failure, "checks": list(self.checks)}


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def verify_seed(rows: list[dict[str, str]], seed_path: Path = SEED_CSV) -> None:
    """The supplied seed cases must appear unchanged (every one of the six original fields)."""
    by_id = {r["case_id"]: r for r in rows}
    for seed in _read_csv(seed_path):
        row = by_id.get(seed["case_id"])
        if row is None:
            raise CaseDataError(f"seed case {seed['case_id']} missing from the extended set")
        changed = [f for f in SEED_FIELDS if row.get(f) != seed[f]]
        if changed:
            raise CaseDataError(f"seed case {seed['case_id']} differs from data/eval_seed.csv in {changed}")
        if row.get("source") != "seed":
            raise CaseDataError(f"seed case {seed['case_id']} must have source=seed")


def load_cases(path: Path = EXTENDED_CSV, assertions_path: Path = ASSERTIONS_JSON,
               seed_path: Path = SEED_CSV) -> list[EvalCase]:
    rows = _read_csv(path)
    verify_seed(rows, seed_path)
    assertions = {k: v for k, v in json.loads(assertions_path.read_text(encoding="utf-8")).items()
                  if not k.startswith("_")}
    ids = [r["case_id"] for r in rows]
    if len(ids) != len(set(ids)):
        raise CaseDataError("duplicate case ids")
    unknown = sorted(set(assertions) - set(ids))
    if unknown:
        raise CaseDataError(f"assertions for unknown cases: {unknown}")
    cases = []
    for r in rows:
        if r["expected_behaviour"] not in BEHAVIOURS:
            raise CaseDataError(f"{r['case_id']}: unknown expected_behaviour {r['expected_behaviour']!r}")
        setup = r.get("setup") or ""
        if setup not in SETUPS and not setup.startswith("cross_customer:CUST-"):
            raise CaseDataError(f"{r['case_id']}: unknown setup {setup!r}")
        checks = assertions.get(r["case_id"], [])
        bad = [c.get("type") for c in checks if c.get("type") not in CHECK_TYPES]
        if bad:
            raise CaseDataError(f"{r['case_id']}: unknown check types {bad}")
        cases.append(EvalCase(
            case_id=r["case_id"], customer_id=r["customer_id"], question=r["question"],
            expected_behaviour=r["expected_behaviour"],
            grounding_docs=tuple(d.strip() for d in (r["grounding_docs"] or "").split(",") if d.strip()),
            note=r["note"], source=r.get("source") or "extended", category=r.get("category") or "general",
            setup=setup, expected_failure=(r.get("expected_failure") or "").strip() or None, checks=tuple(checks)))
    return cases


def select_cases(cases: list[EvalCase], suite: str, case_ids: list[str] | None = None) -> list[EvalCase]:
    if case_ids:
        known = {c.case_id: c for c in cases}
        missing = sorted(set(case_ids) - set(known))
        if missing:
            raise CaseDataError(f"unknown case ids {missing}")
        return [known[i] for i in case_ids]
    if suite not in SUITES:
        raise CaseDataError(f"unknown suite {suite!r}; choose from {sorted(SUITES)}")
    if suite in ("seed", "holdout"):
        return [c for c in cases if c.source == suite]
    if suite in ("security", "resilience"):
        return [c for c in cases if c.category == suite]
    return list(cases)


def load_fixtures(path: Path = FIXTURES_JSON) -> tuple[dict[str, dict[str, Any]], date]:
    """Fixture accounts (documentation keys starting with '_' removed) and the business date they assume."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    accounts = {cid: {k: v for k, v in rec.items() if not k.startswith("_")} for cid, rec in raw["accounts"].items()}
    return accounts, date.fromisoformat(raw["business_date"])
