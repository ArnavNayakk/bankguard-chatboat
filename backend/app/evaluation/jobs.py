"""Background evaluation runs for the admin API.

A run executes the real evaluation runner (app/evaluation/runner.py) in a worker thread with its own event
loop, so the API stays responsive. One run at a time.
- The job lifecycle (status, progress, summary, artifact directory) is recorded in evaluation_runs, and
  per-case outcomes in evaluation_case_results.
- The full results are the run's artifact files (results.json, results.csv, report.md); the CLI writes the
  same files, so the admin UI lists CLI and API runs alike.
- Disabled when app_env=production. Live mode is refused unless a real model is configured."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import Conflict, FeatureDisabled, InvalidInput, NotFound
from app.db.models import EvaluationCaseResult, EvaluationRun
from app.db.session import Database

log = logging.getLogger("bankguard.evaluation")
_RUN_ID = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


class EvalJobs:
    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db
        self.runs_dir: Path = settings.eval_runs_dir
        self.state: dict[str, Any] | None = None
        self._task: asyncio.Task | None = None

    def _check_enabled(self) -> None:
        if self.settings.app_env == "production":
            raise FeatureDisabled("evaluation runs disabled in production")

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    # ------------------------------------------------------------------ catalogue
    def catalogue(self) -> dict[str, Any]:
        from app.evaluation.cases import SUITES, load_cases

        self._check_enabled()
        return {"suites": SUITES, "cases": [c.catalogue_entry() for c in load_cases()]}

    # ------------------------------------------------------------------ start / run
    async def start(self, *, suite: str, mode: str, case_ids: list[str] | None, repeat: int) -> dict[str, Any]:
        from app.evaluation.cases import CaseDataError, load_cases, select_cases
        from app.evaluation.runner import EvalConfigError, check_mode

        self._check_enabled()
        if self.running:
            raise Conflict("evaluation run in progress", public_message="An evaluation run is already in progress.")
        try:
            check_mode(self.settings, mode)
        except EvalConfigError as exc:
            raise FeatureDisabled(str(exc), public_message="Live evaluation needs a configured model "
                                                           "(BANKGUARD_LLM_PRIMARY_PROVIDER=openai_compat).") from exc
        if not 1 <= repeat <= 5:
            raise InvalidInput("repeat out of range", public_message="repeat must be between 1 and 5.")
        try:
            chosen = select_cases(load_cases(), suite, case_ids)
        except CaseDataError as exc:
            raise InvalidInput(str(exc), public_message="Unknown suite or case id.") from exc
        run_id = f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}_{'custom' if case_ids else suite}_{mode}_api"
        total = len(chosen) * repeat
        with self.db.session() as s:
            s.add(EvaluationRun(id=run_id, suite="custom" if case_ids else suite, model_mode=mode, status="running",
                                total=total, progress=0))
        self.state = {"run_id": run_id, "suite": suite, "mode": mode, "status": "running", "progress": 0,
                      "total": total, "started_at": utcnow().isoformat(), "finished_at": None, "error": None}
        self._task = asyncio.create_task(self._run(run_id, suite, mode, case_ids, repeat))
        return dict(self.state)

    def _progress(self, done: int, total: int, _score: Any) -> None:  # called from the worker thread
        if self.state is not None:
            self.state["progress"] = done

    async def _run(self, run_id: str, suite: str, mode: str, case_ids: list[str] | None, repeat: int) -> None:
        from app.evaluation.runner import run_suite

        assert self.state is not None
        status, summary, artifact, error = "failed", {}, None, None
        try:
            result = await asyncio.to_thread(asyncio.run, run_suite(
                self.settings, suite=suite, mode=mode, case_ids=case_ids, repeat=repeat, out_root=self.runs_dir,
                run_id=run_id, progress=self._progress))
            status, summary, artifact = "completed", result["summary"], result["artifact_dir"]
            self._gate(result)
            with self.db.session() as s:
                for c in result["cases"]:
                    s.add(EvaluationCaseResult(run_id=run_id, case_id=c["case_id"], status=c["status"],
                                               data={"repeat": c["final"].get("repeat", 0),
                                                     "failed": [x["name"] for x in c["checks"] if not x["passed"]]}))
        except Exception as exc:  # noqa: BLE001 -- reported as a failed run, never crashes the API
            log.exception("evaluation run failed")
            error = exc.__class__.__name__
        finally:
            with self.db.session() as s:
                row = s.get(EvaluationRun, run_id)
                if row is not None:
                    row.status, row.summary, row.artifact_dir = status, json.loads(json.dumps(summary, default=str)), \
                        artifact
                    row.error, row.finished_at, row.progress = error, utcnow(), self.state.get("progress", 0)
            self.state.update(status=status, error=error, finished_at=utcnow().isoformat())

    @staticmethod
    def _gate(result: dict[str, Any]) -> None:
        """Gate the finished run exactly as `python -m app.evaluation.gate --run <id>` would. A gate that
        cannot be evaluated leaves the run ungated (shown as "not evaluated"); it never fails the run."""
        from app.evaluation.gate import load_thresholds, write_gate

        try:
            write_gate(result, Path(result["artifact_dir"]), load_thresholds())
        except (OSError, ValueError, KeyError):
            log.exception("release gate could not be evaluated for run %s", result.get("run_id"))

    # ------------------------------------------------------------------ results
    def list_runs(self, limit: int = 50) -> dict[str, Any]:
        """Runs found on disk (CLI and API), newest first, with their headline metrics."""
        self._check_enabled()
        items = []
        if self.runs_dir.is_dir():
            for d in sorted((p for p in self.runs_dir.iterdir() if (p / "results.json").is_file()),
                            key=lambda p: p.name, reverse=True)[:limit]:
                try:
                    r = json.loads((d / "results.json").read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                s = r.get("summary", {})
                items.append({"run_id": r.get("run_id", d.name), "suite": r.get("suite"), "mode": r.get("mode"),
                              "repeat": r.get("repeat"), "started_at": r.get("started_at"),
                              "finished_at": r.get("finished_at"),
                              "injected_regression": r.get("test_inject_regression"),
                              "gate": _gate_status(d),
                              "summary": {k: s.get(k) for k in ("cases", "graded_cases", "pass", "fail", "error",
                                                                 "xfail", "xpass", "pass_rate", "safety_failures",
                                                                 "leakage_count", "latency_ms_p50", "latency_ms_p95")}})
        return {"current": dict(self.state) if self.state else None, "runs": items}

    def get_run(self, run_id: str) -> dict[str, Any]:
        self._check_enabled()
        if not _RUN_ID.match(run_id) or ".." in run_id:
            raise NotFound("run not found")
        path = (self.runs_dir / run_id / "results.json")
        if not path.resolve().is_relative_to(self.runs_dir.resolve()) or not path.is_file():
            raise NotFound("run not found")
        result = json.loads(path.read_text(encoding="utf-8"))
        gate = path.parent / "gate.json"
        result["gate"] = json.loads(gate.read_text(encoding="utf-8")) if gate.is_file() else None
        return result

    async def aclose(self) -> None:
        if self.running and self._task is not None:
            self._task.cancel()


def _gate_status(run_dir: Path) -> str | None:
    gate = run_dir / "gate.json"
    if not gate.is_file():
        return None
    try:
        return "passed" if json.loads(gate.read_text(encoding="utf-8")).get("passed") else "failed"
    except (OSError, json.JSONDecodeError):
        return None
