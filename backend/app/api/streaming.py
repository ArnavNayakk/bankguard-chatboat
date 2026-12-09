"""Server-sent events for one customer turn: real stage progress, then the complete validated answer.

Why not stream tokens: every financial statement must pass the validator (evidence, numbers, trust,
privacy) before the customer sees it, and a sentence cannot be validated until it is complete. Streaming
raw model tokens would show unverified figures that might then be withdrawn. So the stream carries only
fixed stage labels while the pipeline runs (no message text, numbers or account data), and the answer is
sent once, after validation, in exactly the shape POST /agent/query returns.

Events:
  event: stage   data: {"stage": "<label>"}                 one per stage, in order, de-duplicated
  event: result  data: {"response": {...}, "replayed": bool} exactly once, last
  event: error   data: {"error": {"code", "message"}}       instead of result, if the turn failed

Errors found before any stage starts (an invalid message, someone else's conversation) are returned as a
normal JSON error with its HTTP status, not as a stream. A client that disconnects does not cancel the
turn: it completes and is stored, so a retry with the same client_request_id replays it.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends
from sse_starlette.sse import EventSourceResponse

from app.api.customer import AgentQuery
from app.api.deps import customer_session, get_container
from app.container import Container
from app.core.errors import BankGuardError
from app.services.session_service import SessionInfo

log = logging.getLogger("bankguard.api")
router = APIRouter(prefix="/api/v1", tags=["customer"])

# asyncio keeps only weak references to tasks: hold turns that outlive a disconnected stream until done.
_detached: set[asyncio.Task] = set()


def _keep_until_done(task: asyncio.Task) -> None:
    _detached.add(task)

    def _done(t: asyncio.Task) -> None:
        _detached.discard(t)
        if not t.cancelled() and t.exception() is not None:
            log.info("turn finished with an error after its stream ended",
                     extra={"data": {"error": t.exception().__class__.__name__}})

    task.add_done_callback(_done)

# Span-name prefix -> customer-facing label. Order matters only for readability; the first match wins.
STAGES: tuple[tuple[str, str], ...] = (
    ("tool.get_account_state", "Checking your account"),
    ("agent.classify", "Understanding your question"),
    ("llm.classify", "Understanding your question"),
    ("retrieval.", "Searching the bank's policies"),
    ("rules.", "Applying the policy rules"),
    ("tool.raise_service_request", "Raising your service request"),
    ("agent.draft", "Writing the answer"),
    ("llm.draft", "Writing the answer"),
    ("agent.validate", "Checking every statement against its source"),
)


def stage_label(span_name: str) -> str | None:
    return next((label for prefix, label in STAGES if span_name.startswith(prefix)), None)


def _event(kind: str, payload: dict) -> dict[str, str]:
    return {"event": kind, "data": json.dumps(payload, ensure_ascii=False)}


@router.post("/agent/query/stream")
async def agent_query_stream(body: AgentQuery, info: SessionInfo = Depends(customer_session),  # noqa: B008
                             c: Container = Depends(get_container)) -> EventSourceResponse:  # noqa: B008
    assert info.customer_id is not None
    loop = asyncio.get_running_loop()
    stages: asyncio.Queue[str] = asyncio.Queue()

    def on_span(name: str) -> None:  # may be called from a worker thread
        label = stage_label(name)
        if label is not None:
            loop.call_soon_threadsafe(stages.put_nowait, label)

    task = asyncio.create_task(c.agent_service.ask(
        customer_id=info.customer_id, message=body.message, client_request_id=body.client_request_id,
        conversation_id=body.conversation_id, session_id=info.session_id, progress=on_span))
    _keep_until_done(task)

    # Wait for the first stage or an early failure, so input errors keep their HTTP status.
    first = asyncio.ensure_future(stages.get())
    await asyncio.wait({first, task}, return_when=asyncio.FIRST_COMPLETED)
    if task.done() and not first.done():
        first.cancel()
        task.result()  # re-raises BankGuardError -> normal JSON error response

    async def events() -> AsyncIterator[dict[str, str]]:
        sent: set[str] = set()
        pending: asyncio.Future[str] | None = first
        try:
            while True:
                waiters: set[asyncio.Future] = {task}
                if pending is not None:
                    waiters.add(pending)
                await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
                if pending is not None and pending.done():
                    label = pending.result()
                    if label not in sent:
                        sent.add(label)
                        yield _event("stage", {"stage": label})
                    pending = None
                if task.done():
                    break
                if pending is None:
                    pending = asyncio.ensure_future(stages.get())
            if pending is not None and not pending.done():
                pending.cancel()
            pending = None
            # The turn finished: stages queued just before it ended (often validation) are still owed.
            # call_soon_threadsafe callbacks from worker threads run on the next loop pass, so yield once first.
            await asyncio.sleep(0)
            while not stages.empty():
                label = stages.get_nowait()
                if label not in sent:
                    sent.add(label)
                    yield _event("stage", {"stage": label})
            try:
                result = task.result()
            except BankGuardError as exc:
                yield _event("error", {"error": {"code": exc.code, "message": exc.public_message}})
                return
            except Exception:  # noqa: BLE001 -- the customer gets the generic message, the log the detail
                log.exception("streamed turn failed")
                yield _event("error", {"error": {"code": "INTERNAL_ERROR", "message": BankGuardError.public_message}})
                return
            yield _event("result", {"response": result.customer_view, "replayed": result.replayed})
        finally:
            if pending is not None and not pending.done():
                pending.cancel()
            # Deliberately NOT cancelling `task` on disconnect: the turn finishes and is stored.

    return EventSourceResponse(events(), ping=15)
