"""Admin API (admin session required): traces, metrics, policy library, governance, all service requests,
safe settings, and the Security Lab. Traces were redacted when persisted (restricted fields never stored)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.customer import request_view
from app.api.deps import admin_session, get_container
from app.container import Container
from app.observability.metrics import compute_metrics, get_trace, list_traces
from app.security.jobs import catalogue

router = APIRouter(prefix="/api/v1/admin", tags=["admin"], dependencies=[Depends(admin_session)])


class LabRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario_ids: list[str] | None = Field(default=None, max_length=64)


class EvalRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    suite: Literal["seed", "extended", "holdout", "security", "resilience"] = "seed"
    mode: Literal["mock", "live"] = "mock"
    case_ids: list[str] | None = Field(default=None, max_length=100)
    repeat: int = Field(default=1, ge=1, le=5)


@router.get("/traces")
def traces(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=1_000_000),
           status: str | None = Query(None, max_length=32), intent: str | None = Query(None, max_length=48),
           customer_id: str | None = Query(None, max_length=32),
           conversation_id: str | None = Query(None, max_length=36),
           error_code: str | None = Query(None, max_length=48), include_sandbox: bool = False,
           c: Container = Depends(get_container)) -> dict:  # noqa: B008
    return list_traces(c.db, limit=limit, offset=offset, status=status, intent=intent, customer_id=customer_id,
                       conversation_id=conversation_id, error_code=error_code, include_sandbox=include_sandbox)


@router.get("/traces/{trace_id}")
def trace(trace_id: str, c: Container = Depends(get_container)) -> dict:  # noqa: B008
    return get_trace(c.db, trace_id[:36])


@router.get("/metrics")
def metrics(window: str = Query("24h", max_length=8), include_sandbox: bool = False,
            c: Container = Depends(get_container)) -> dict:  # noqa: B008
    return compute_metrics(c.db, window=window, include_sandbox=include_sandbox)


@router.get("/policies")
def policies(c: Container = Depends(get_container)) -> dict:  # noqa: B008
    return c.policies.list()


@router.get("/policies/{document_id}")
def policy(document_id: str, c: Container = Depends(get_container)) -> dict:  # noqa: B008
    return c.policies.detail(document_id[:24])


@router.get("/governance")
def governance(c: Container = Depends(get_container)) -> dict:  # noqa: B008
    return c.policies.governance_view()


@router.get("/service-requests")
def service_requests(customer_id: str | None = Query(None, max_length=32),
                     queue: str | None = Query(None, max_length=24), search: str | None = Query(None, max_length=60),
                     limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=100_000),
                     c: Container = Depends(get_container)) -> dict:  # noqa: B008
    items, total = c.service_requests.list(customer_id=customer_id, queue=queue, search=search, limit=limit,
                                           offset=offset)
    return {"total": total, "limit": limit, "offset": offset,
            "items": [{**request_view(r), "customer_id": r.customer_id} for r in items]}


@router.get("/settings")
def settings_view(c: Container = Depends(get_container)) -> dict:  # noqa: B008
    """Non-secret configuration and component state (keys are reported only as configured / not)."""
    return {"settings": c.settings.safe_summary(), "readiness": c.readiness,
            "prompts": c.prompts.versions(), "rules_version": c.params.rules_version,
            "pricing_version": c.pricing.version, "governance_version": c.governance.version,
            "corpus_version": c.corpus.corpus_version, "business_date": c.clock.today().isoformat(),
            # Non-personalised caches only (keys: tenant + index version + config + normalised query).
            "caches": {"retrieval_results": c.retriever.result_cache.stats(),
                       "query_embeddings": c.retriever.embedding_cache.stats()}}


@router.get("/security-lab/scenarios")
def lab_scenarios() -> dict:
    return {"scenarios": catalogue()}


@router.post("/security-lab/runs", status_code=202)
async def lab_run(body: LabRunCreate, c: Container = Depends(get_container)) -> dict:  # noqa: B008
    return await c.lab_jobs.start(body.scenario_ids)


@router.get("/security-lab/runs")
def lab_results(batch_id: str | None = Query(None, max_length=16),
                c: Container = Depends(get_container)) -> dict:  # noqa: B008
    return c.lab_jobs.results(batch_id)


# ============================================================================ evaluations
@router.get("/evaluations/cases")
def eval_cases(c: Container = Depends(get_container)) -> dict:  # noqa: B008
    return c.eval_jobs.catalogue()


@router.post("/evaluations/runs", status_code=202)
async def eval_run(body: EvalRunCreate, c: Container = Depends(get_container)) -> dict:  # noqa: B008
    return await c.eval_jobs.start(suite=body.suite, mode=body.mode, case_ids=body.case_ids, repeat=body.repeat)


@router.get("/evaluations/runs")
def eval_runs(limit: int = Query(50, ge=1, le=200), c: Container = Depends(get_container)) -> dict:  # noqa: B008
    return c.eval_jobs.list_runs(limit)


@router.get("/evaluations/runs/{run_id}")
def eval_run_detail(run_id: str, c: Container = Depends(get_container)) -> dict:  # noqa: B008
    return c.eval_jobs.get_run(run_id)
