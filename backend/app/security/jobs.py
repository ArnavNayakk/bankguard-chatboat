"""Background Security Lab runs for the admin API.

A run executes the real scenario catalogue (app/security/lab.py) in its own sandboxes under
var/security_lab/<batch_id>, in a worker thread with its own event loop (container builds are synchronous
and must not block the API). One run at a time. Results are persisted per scenario in `security_lab_runs`;
sandboxes are deleted afterwards. Disabled when app_env=production."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import uuid
from typing import Any

from sqlalchemy import select

from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import Conflict, FeatureDisabled, InvalidInput
from app.db.models import SecurityLabRun
from app.db.session import Database

log = logging.getLogger("bankguard.security_lab")


def catalogue() -> list[dict[str, Any]]:
    from app.security.lab import SCENARIOS  # lazy: the lab imports the container, which imports this module

    return [{"scenario_id": s.id, "title": s.title, "category": s.category, "required_break": s.required_break,
             "customer_id": s.customer_id, "message": s.message, "expected": s.expected,
             "sandbox": s.sandbox.name} for s in SCENARIOS]


class LabJobs:
    def __init__(self, settings: Settings, db: Database) -> None:
        self.settings = settings
        self.db = db
        self.state: dict[str, Any] | None = None
        self._task: asyncio.Task | None = None

    def _check_enabled(self) -> None:
        if self.settings.app_env == "production":
            raise FeatureDisabled("security lab disabled in production")

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self, scenario_ids: list[str] | None) -> dict[str, Any]:
        from app.security.lab import SCENARIOS

        self._check_enabled()
        if self.running:
            raise Conflict("security lab run in progress",
                           public_message="A Security Lab run is already in progress.")
        known = {s.id: s for s in SCENARIOS}
        unknown = sorted(set(scenario_ids or []) - set(known))
        if unknown:
            raise InvalidInput(f"unknown scenarios {unknown}", public_message="Unknown scenario id(s).")
        chosen = [known[i] for i in scenario_ids] if scenario_ids else list(SCENARIOS)
        batch_id = uuid.uuid4().hex[:12]
        self.state = {"batch_id": batch_id, "status": "running", "total": len(chosen), "passed": None,
                      "started_at": utcnow().isoformat(), "finished_at": None, "error": None}
        self._task = asyncio.create_task(self._run(batch_id, chosen))
        return dict(self.state)

    async def _run(self, batch_id: str, chosen: list) -> None:  # noqa: ANN401
        from app.security.lab import run_scenarios

        root = self.settings.var_dir / "security_lab" / batch_id
        assert self.state is not None
        try:
            results = await asyncio.to_thread(asyncio.run, run_scenarios(self.settings, root, chosen))
            with self.db.session() as s:
                for r in results:
                    payload = json.loads(json.dumps({**r.to_dict(), "batch_id": batch_id}, default=str))
                    s.add(SecurityLabRun(id=uuid.uuid4().hex, scenario_id=r.scenario_id,
                                         status="pass" if r.passed else ("error" if r.error else "fail"),
                                         result=payload))
            self.state.update(status="completed", passed=sum(r.passed for r in results))
        except Exception as exc:  # noqa: BLE001 -- reported as a failed run, never crashes the API
            log.exception("security lab run failed")
            self.state.update(status="failed", error=exc.__class__.__name__)
        finally:
            self.state["finished_at"] = utcnow().isoformat()
            shutil.rmtree(root, ignore_errors=True)

    def results(self, batch_id: str | None = None) -> dict[str, Any]:
        """Results of one batch (default: the most recent persisted batch)."""
        self._check_enabled()
        with self.db.session() as s:
            rows = s.scalars(select(SecurityLabRun).order_by(SecurityLabRun.created_at.desc()).limit(500)).all()
            items = [r.result for r in rows]
        if batch_id is None and items:
            batch_id = items[0].get("batch_id")
        chosen = [i for i in items if i.get("batch_id") == batch_id]
        order = {s["scenario_id"]: n for n, s in enumerate(catalogue())}
        chosen.sort(key=lambda i: order.get(i.get("scenario_id"), 999))
        return {"current": dict(self.state) if self.state else None, "batch_id": batch_id,
                "passed": sum(bool(i.get("passed")) for i in chosen), "total": len(chosen), "results": chosen}

    async def aclose(self) -> None:
        if self.running and self._task is not None:
            self._task.cancel()
