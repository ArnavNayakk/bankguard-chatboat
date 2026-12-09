"""The two supplied tools, implemented to the fixed contracts in data/tools.md:

    get_account_state(customer_id: str) -> dict
    raise_service_request(customer_id: str, category: str, summary: str) -> dict

Both are synchronous (as specified) and are invoked by the agent through asyncio.to_thread so the
400 ms simulated latency never blocks the event loop. Idempotency key, correlation id and authorised
customer scope arrive via the request-scoped context (app.core.context), so the public signatures
are unchanged."""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Callable

from app.core.context import current_context
from app.core.logging import log_event
from app.repositories.accounts import AccountRepository
from app.repositories.service_requests import ServiceRequestRepository
from app.tools.errors import CustomerNotFound, InvalidCategory, ToolAuthorizationError, UpstreamTimeout
from app.tools.faults import FaultInjector
from app.tools.routing import RoutingTable

log = logging.getLogger("bankguard.tools")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
MAX_SUMMARY = 500


def _sanitize_summary(summary: str) -> str:
    text = _CONTROL.sub(" ", str(summary))
    text = " ".join(text.split())
    return text[:MAX_SUMMARY]


class BankingTools:
    def __init__(self, accounts: AccountRepository, requests: ServiceRequestRepository, routing: RoutingTable,
                 *, hours_per_working_day: int, latency_ms: int, faults: FaultInjector,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._accounts = accounts
        self._requests = requests
        self.routing = routing
        self.hours_per_working_day = hours_per_working_day
        self.latency_ms = latency_ms
        self.faults = faults
        self._sleep = sleep

    @property
    def accounts(self) -> AccountRepository:
        return self._accounts

    @staticmethod
    def _check_scope(customer_id: str) -> None:
        ctx = current_context()
        if ctx is not None and ctx.customer_id is not None and ctx.customer_id != customer_id:
            raise ToolAuthorizationError("customer outside the authorised request scope")

    # ------------------------------------------------------------------ contract 1
    def get_account_state(self, customer_id: str) -> dict:
        """Return the customer's record from accounts.json. 400 ms latency; ~1/12 UpstreamTimeout."""
        self._check_scope(customer_id)
        if self.latency_ms:
            self._sleep(self.latency_ms / 1000)
        if self.faults.should_fail():
            log_event(log, "tool.get_account_state", outcome="UpstreamTimeout")
            raise UpstreamTimeout("account service did not respond in time")
        record = self._accounts.get(customer_id)
        if record is None:
            log_event(log, "tool.get_account_state", outcome="CustomerNotFound")
            raise CustomerNotFound(customer_id)
        log_event(log, "tool.get_account_state", outcome="ok", fields=sorted(record))  # names only, no values
        return record

    # ------------------------------------------------------------------ contract 2
    def raise_service_request(self, customer_id: str, category: str, summary: str) -> dict:
        """Create a persisted service request in a POL-SVC-006 queue.
        Returns exactly {"request_id": "SR-...", "queue": "...", "sla_hours": int}."""
        self._check_scope(customer_id)
        queue = self.routing.get(category)
        if queue is None:
            log_event(log, "tool.raise_service_request", outcome="InvalidCategory")
            raise InvalidCategory(f"{category!r} is not a POL-SVC-006 queue")
        if not self._accounts.exists(customer_id):
            raise CustomerNotFound(customer_id)
        ctx = current_context()
        # Without a caller-supplied key every call is a distinct request (no accidental dedupe).
        key = (ctx.idempotency_key if ctx and ctx.idempotency_key else f"adhoc-{uuid.uuid4().hex}")
        stored = self._requests.create_idempotent(
            customer_id=customer_id, queue=queue.name, intent_category=queue.intent_category,
            summary=_sanitize_summary(summary), sla_hours=queue.sla_hours(self.hours_per_working_day),
            sla_policy_text=queue.sla_text, idempotency_key=key,
            correlation_id=ctx.correlation_id if ctx else None,
            conversation_id=ctx.conversation_id if ctx else None,
        )
        outcome = "replayed" if stored.replayed else "created"
        if ctx is not None:
            ctx.tool_notes[stored.request_id] = outcome
        log_event(log, "tool.raise_service_request", outcome=outcome, queue=queue.name,
                  request_id=stored.request_id)
        return {"request_id": stored.request_id, "queue": stored.queue, "sla_hours": stored.sla_hours}


# --------------------------------------------------------------------------------------------
# Module-level functions with the exact contract signatures. The application installs its
# BankingTools instance at startup; these delegate to it.
_installed: BankingTools | None = None


def install(tools: BankingTools) -> None:
    global _installed
    _installed = tools


def _require() -> BankingTools:
    if _installed is None:
        raise RuntimeError("banking tools not installed")
    return _installed


def get_account_state(customer_id: str) -> dict:
    return _require().get_account_state(customer_id)


def raise_service_request(customer_id: str, category: str, summary: str) -> dict:
    return _require().raise_service_request(customer_id, category, summary)
