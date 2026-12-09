"""Liveness and readiness. Liveness = process is serving. Readiness = every *critical* component is OK
(database, corpus, governance, policy-rule drift). Non-critical failures (e.g. semantic engine down,
BM25-only) report `degraded` with HTTP 200 so the service stays up but the state is visible."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(tags=["health"])


@router.get("/health/live")
async def live() -> dict:
    return {"status": "alive"}


@router.get("/health/ready")
async def ready(request: Request) -> JSONResponse:
    container = request.app.state.container
    checks = dict(container.readiness)
    try:
        checks["database"] = {"ok": container.db.ping(), "critical": True}
    except Exception:  # noqa: BLE001 -- report, never raise from a health probe
        checks["database"] = {"ok": False, "critical": True, "reason": "database unreachable"}
    critical_ok = all(c.get("ok") for c in checks.values() if c.get("critical", True))
    all_ok = all(c.get("ok") for c in checks.values())
    status = "ready" if all_ok else ("degraded" if critical_ok else "not_ready")
    # Only booleans + short reasons are exposed; no paths, secrets or stack traces.
    public = {k: {"ok": bool(v.get("ok")), "critical": bool(v.get("critical", True)),
                  **({"reason": v["reason"]} if v.get("reason") else {})} for k, v in checks.items()}
    return JSONResponse({"status": status, "checks": public}, status_code=200 if critical_ok else 503)
