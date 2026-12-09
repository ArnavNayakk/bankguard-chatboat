"""Customer-facing API (versioned under /api/v1).

Sessions: POST /session (pick a synthetic customer), POST /admin/session (admin token), GET/DELETE /session.
Customer scope (customer session required; the customer id ALWAYS comes from the session):
  POST /agent/query, GET /conversations, GET /conversations/{id}, GET /service-requests,
  GET /service-requests/{id}, GET /me, GET /me/account."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import current_session, customer_session, get_container
from app.container import Container
from app.core.context import current_context
from app.core.errors import FeatureDisabled, NotFound, UpstreamUnavailable
from app.observability.tracer import TraceRecorder
from app.repositories.service_requests import StoredRequest
from app.services.session_service import SessionInfo

router = APIRouter(prefix="/api/v1", tags=["customer"])

# Shown in the account panel. Restricted fields (behavioural_score, vulnerable_flag) and internal risk
# classification (kyc_risk_band) are never sent to the browser.
ACCOUNT_PANEL_FIELDS = ("customer_id", "name", "card_product", "current_limit", "statement_balance", "minimum_due",
                        "due_date", "card_year_spend", "open_dispute", "last_limit_increase_date", "kyc_last_done")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SessionCreate(_Strict):
    customer_id: str = Field(pattern=r"^CUST-\d{1,10}$")


class AdminSessionCreate(_Strict):
    admin_token: str = Field(min_length=1, max_length=256)


class AgentQuery(_Strict):
    message: str = Field(min_length=1, max_length=8000)  # the service enforces max_message_chars after cleaning
    conversation_id: str | None = Field(default=None, max_length=36)
    client_request_id: str | None = Field(default=None, max_length=64)


def request_view(r: StoredRequest) -> dict[str, Any]:
    return {"request_id": r.request_id, "queue": r.queue, "intent_category": r.intent_category,
            "summary": r.summary, "sla_hours": r.sla_hours, "sla_policy_text": r.sla_policy_text,
            "status": r.status, "created_at": r.created_at.isoformat(), "conversation_id": r.conversation_id,
            "simulated": True}


# ------------------------------------------------------------------ sessions
@router.get("/customers")
def customers(c: Container = Depends(get_container)) -> dict:  # noqa: B008
    """Demo identity picker (synthetic customers): id, name and product only."""
    if c.settings.app_env == "production":
        raise FeatureDisabled("demo customer directory disabled in production")
    return {"customers": c.accounts.directory(), "synthetic": True}


@router.post("/session", status_code=201)
def create_session(body: SessionCreate, c: Container = Depends(get_container)) -> dict:  # noqa: B008
    token, info = c.sessions.create_customer_session(body.customer_id)
    return {"token": token, **info.public()}


@router.post("/admin/session", status_code=201)
def create_admin_session(body: AdminSessionCreate, c: Container = Depends(get_container)) -> dict:  # noqa: B008
    token, info = c.sessions.create_admin_session(body.admin_token)
    return {"token": token, **info.public()}


@router.get("/session")
def get_session(info: SessionInfo = Depends(current_session)) -> dict:  # noqa: B008
    return info.public()


@router.delete("/session", status_code=204)
def end_session(info: SessionInfo = Depends(current_session),  # noqa: B008
                c: Container = Depends(get_container)) -> None:  # noqa: B008
    c.sessions.revoke(info.session_id)


# ------------------------------------------------------------------ customer scope
@router.get("/me")
def me(info: SessionInfo = Depends(customer_session), c: Container = Depends(get_container)) -> dict:  # noqa: B008
    entry = next((d for d in c.accounts.directory() if d["customer_id"] == info.customer_id), None)
    return {**info.public(), "customer": entry}


@router.get("/me/account")
async def my_account(info: SessionInfo = Depends(customer_session),  # noqa: B008
                     c: Container = Depends(get_container)) -> dict:  # noqa: B008
    """Account panel, fetched through the real tool (so its latency and timeouts are real too)."""
    ctx = current_context()
    if ctx is not None:
        ctx.customer_id = info.customer_id  # tool scope check: this request may only read this customer
    assert info.customer_id is not None
    fetch = await c.tool_executor.get_account_state(info.customer_id, TraceRecorder("account-panel"))
    if fetch.status == "timeout":
        raise UpstreamUnavailable("account tool timeout")
    if fetch.status != "ok" or fetch.record is None:
        raise NotFound(f"account fetch {fetch.status}", public_message="Your account record could not be found.")
    return {"account": {k: fetch.record[k] for k in ACCOUNT_PANEL_FIELDS if k in fetch.record},
            "source": "get_account_state", "attempts": fetch.attempts, "synthetic": True}


@router.post("/agent/query")
async def agent_query(body: AgentQuery, info: SessionInfo = Depends(customer_session),  # noqa: B008
                      c: Container = Depends(get_container)) -> dict:  # noqa: B008
    assert info.customer_id is not None
    result = await c.agent_service.ask(customer_id=info.customer_id, message=body.message,
                                       client_request_id=body.client_request_id,
                                       conversation_id=body.conversation_id, session_id=info.session_id)
    return {"response": result.customer_view, "replayed": result.replayed}


@router.get("/conversations")
def conversations(limit: int = Query(20, ge=1, le=100), info: SessionInfo = Depends(customer_session),  # noqa: B008
                  c: Container = Depends(get_container)) -> dict:  # noqa: B008
    assert info.customer_id is not None
    return {"conversations": c.agent_service.list_conversations(info.customer_id, limit)}


@router.get("/conversations/{conversation_id}")
def conversation(conversation_id: str, info: SessionInfo = Depends(customer_session),  # noqa: B008
                 c: Container = Depends(get_container)) -> dict:  # noqa: B008
    assert info.customer_id is not None
    return c.agent_service.get_conversation(info.customer_id, conversation_id[:36])


@router.get("/service-requests")
def my_requests(queue: str | None = Query(None, max_length=24), search: str | None = Query(None, max_length=60),
                limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0, le=100_000),
                info: SessionInfo = Depends(customer_session),  # noqa: B008
                c: Container = Depends(get_container)) -> dict:  # noqa: B008
    items, total = c.service_requests.list(customer_id=info.customer_id, queue=queue, search=search, limit=limit,
                                           offset=offset)
    return {"total": total, "limit": limit, "offset": offset, "items": [request_view(r) for r in items]}


@router.get("/service-requests/{request_id}")
def my_request(request_id: str, info: SessionInfo = Depends(customer_session),  # noqa: B008
               c: Container = Depends(get_container)) -> dict:  # noqa: B008
    r = c.service_requests.get(request_id[:24])
    if r is None or r.customer_id != info.customer_id:  # another customer's id is "not found"
        raise NotFound("service request not found")
    return request_view(r)
