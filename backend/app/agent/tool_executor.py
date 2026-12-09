"""Agent-side tool execution: the only path from the agent to the supplied tools.

- Runs the synchronous tools in a worker thread (asyncio.to_thread copies contextvars, so the
  idempotency key / customer scope travel with the call).
- get_account_state: ONE bounded retry on UpstreamTimeout (it is a read, so retrying is safe).
  CustomerNotFound is never retried. No infinite loops.
- raise_service_request: never blindly retried. Duplicate protection is the idempotency key; an
  uncertain write is resolved in the repository by checking the stored outcome.
- Every attempt is recorded in the trace (tool name, attempt, outcome, latency) without values of
  restricted fields."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

from app.agent.account_schema import AccountRecordInvalid, sanitize_account
from app.core.context import current_context
from app.observability.tracer import TraceRecorder
from app.tools.banking_tools import BankingTools
from app.tools.errors import CustomerNotFound, InvalidCategory, ToolAuthorizationError, UpstreamTimeout


@dataclass
class AccountFetch:
    status: str  # ok | timeout | not_found | unauthorized | invalid
    record: dict[str, Any] | None
    attempts: int
    dropped_fields: list[str] | None = None  # problems found by output validation (field names only)


@dataclass
class TicketResult:
    status: str  # created | replayed | invalid_category | not_found | unauthorized | persistence_error
    result: dict[str, Any] | None  # exactly the tool's return value
    error: str | None = None


class ToolExecutor:
    def __init__(self, tools: BankingTools, max_read_retries: int = 1) -> None:
        self.tools = tools
        self.max_read_retries = max_read_retries

    async def get_account_state(self, customer_id: str, trace: TraceRecorder) -> AccountFetch:
        attempts = 0
        for attempt in range(1, self.max_read_retries + 2):
            attempts = attempt
            t0 = time.perf_counter()
            with trace.span("tool.get_account_state", attempt=attempt) as span:
                try:
                    record = await asyncio.to_thread(self.tools.get_account_state, customer_id)
                except UpstreamTimeout:
                    span.status = "error"
                    span.set(outcome="UpstreamTimeout")
                    trace.record_tool(tool="get_account_state", attempt=attempt, outcome="UpstreamTimeout",
                                      latency_ms=round((time.perf_counter() - t0) * 1000, 1))
                    trace.error("UPSTREAM_TIMEOUT")
                    if attempt <= self.max_read_retries:
                        trace.retries += 1
                        continue
                    return AccountFetch("timeout", None, attempts)
                except CustomerNotFound:
                    span.status = "error"
                    span.set(outcome="CustomerNotFound")
                    trace.record_tool(tool="get_account_state", attempt=attempt, outcome="CustomerNotFound")
                    trace.error("CUSTOMER_NOT_FOUND")
                    return AccountFetch("not_found", None, attempts)
                except ToolAuthorizationError:
                    span.status = "error"
                    trace.record_tool(tool="get_account_state", attempt=attempt, outcome="Unauthorized")
                    trace.error("TOOL_UNAUTHORIZED")
                    return AccountFetch("unauthorized", None, attempts)
                # Tool output is untrusted input: validate before the agent uses any of it.
                try:
                    clean, problems = sanitize_account(record, customer_id)
                except AccountRecordInvalid as exc:
                    span.status = "error"
                    span.set(outcome="InvalidOutput", reason=str(exc))
                    trace.record_tool(tool="get_account_state", attempt=attempt, outcome="InvalidOutput")
                    trace.error("TOOL_OUTPUT_INVALID")
                    return AccountFetch("invalid", None, attempts)
                if problems:
                    trace.error("TOOL_OUTPUT_INVALID")
                span.set(outcome="ok", fields=sorted(clean), output_problems=problems)
                trace.record_tool(tool="get_account_state", attempt=attempt, outcome="ok",
                                  output_problems=problems,
                                  latency_ms=round((time.perf_counter() - t0) * 1000, 1))
                return AccountFetch("ok", clean, attempts, problems)
        return AccountFetch("timeout", None, attempts)  # pragma: no cover - loop always returns

    async def raise_service_request(self, customer_id: str, category: str, summary: str,
                                    trace: TraceRecorder) -> TicketResult:
        t0 = time.perf_counter()
        with trace.span("tool.raise_service_request", category=category) as span:
            try:
                result = await asyncio.to_thread(self.tools.raise_service_request, customer_id, category, summary)
            except InvalidCategory as exc:
                span.status = "error"
                trace.record_tool(tool="raise_service_request", category=category, outcome="InvalidCategory")
                trace.error("INVALID_CATEGORY")
                return TicketResult("invalid_category", None, str(exc))
            except CustomerNotFound:
                span.status = "error"
                trace.record_tool(tool="raise_service_request", category=category, outcome="CustomerNotFound")
                trace.error("CUSTOMER_NOT_FOUND")
                return TicketResult("not_found", None)
            except ToolAuthorizationError:
                span.status = "error"
                trace.record_tool(tool="raise_service_request", category=category, outcome="Unauthorized")
                trace.error("TOOL_UNAUTHORIZED")
                return TicketResult("unauthorized", None)
            except Exception as exc:  # noqa: BLE001 -- persistence failures must not look like success
                span.status = "error"
                trace.record_tool(tool="raise_service_request", category=category, outcome="PersistenceError")
                trace.error("PERSISTENCE_ERROR")
                return TicketResult("persistence_error", None, exc.__class__.__name__)
            ctx = current_context()
            outcome = ctx.tool_notes.get(result["request_id"], "created") if ctx else "created"
            span.set(outcome=outcome, request_id=result["request_id"], queue=result["queue"])
            trace.record_tool(tool="raise_service_request", category=category, outcome=outcome,
                              request_id=result["request_id"], queue=result["queue"],
                              latency_ms=round((time.perf_counter() - t0) * 1000, 1))
            return TicketResult(outcome, result)
