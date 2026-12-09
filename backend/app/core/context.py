"""Request-scoped context carried through asyncio tasks and asyncio.to_thread via contextvars.

This is how the fixed tool contract `raise_service_request(customer_id, category, summary)` receives
an idempotency key and correlation id without changing its public signature."""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass
class RequestContext:
    correlation_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    trace_id: str | None = None
    conversation_id: str | None = None
    customer_id: str | None = None  # authorised customer scope for this request
    idempotency_key: str | None = None
    sandbox: str | None = None  # e.g. "eval:<run_id>" -- isolates persistence
    # Side channel for tool outcomes that are not part of the fixed return contract
    # (e.g. request_id -> "created" | "replayed"). Shared by reference with to_thread workers.
    tool_notes: dict[str, str] = field(default_factory=dict)


_current: ContextVar[RequestContext | None] = ContextVar("bankguard_request_ctx", default=None)


def current_context() -> RequestContext | None:
    return _current.get()


def set_context(ctx: RequestContext):  # returns a token for reset()
    return _current.set(ctx)


def reset_context(token) -> None:  # type: ignore[no-untyped-def]
    _current.reset(token)


def correlation_id() -> str | None:
    ctx = _current.get()
    return ctx.correlation_id if ctx else None
