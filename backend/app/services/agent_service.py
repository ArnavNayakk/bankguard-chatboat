"""Agent service: conversations, request context, idempotent replay and trace persistence around the
orchestrator.

- A conversation belongs to exactly one customer; another customer's conversation id is reported as
  "not found" (existence is not revealed).
- (conversation_id, client_request_id) identifies a turn. Re-sending the same turn returns the stored
  response without re-running the agent; if a turn was interrupted after the user message was stored, it
  is re-run and the idempotency key (derived from the same pair) makes any service request replay rather
  than duplicate.
- A first turn has no conversation id yet, so a new conversation's id is derived from (customer,
  client_request_id): a retried or double-submitted first message lands in the same conversation and is
  covered by the same idempotency (found by the evaluation suite, case EX-052).
- The request deadline is a backstop: on expiry the customer gets a labelled temporary failure.
- Traces and spans are persisted with restricted values redacted, plus model usage and cost."""

from __future__ import annotations

import asyncio
import hashlib
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.agent.intents import Intent, IntentResult
from app.agent.orchestrator import AgentOrchestrator, TurnInput, TurnResult
from app.core.clock import utcnow
from app.core.config import Settings
from app.core.context import RequestContext, current_context, reset_context, set_context
from app.core.errors import InvalidInput, NotFound
from app.core.logging import redact
from app.db.models import Conversation, Message, Span, Trace
from app.db.session import Database
from app.llm.pricing import PricingTable
from app.observability.tracer import TraceRecorder

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
_CLIENT_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
_CONVERSATION_NS = uuid.UUID("5d6f2a8e-3c1b-4e7a-9f0d-2b8c4a6e1f37")  # fixed namespace for derived ids


def clean_message(message: str, max_chars: int) -> str:
    text = _CONTROL.sub("", message or "").strip()
    if not text:
        raise InvalidInput("message must not be empty")
    if len(text) > max_chars:
        raise InvalidInput(f"message must be at most {max_chars} characters")
    return text


def idempotency_key(conversation_id: str, client_request_id: str) -> str:
    return hashlib.sha256(f"{conversation_id}:{client_request_id}".encode()).hexdigest()


@dataclass
class AskResult:
    response: dict[str, Any]  # full AgentResponse JSON (use customer_view for customers)
    customer_view: dict[str, Any]
    trace_id: str
    replayed: bool


class AgentService:
    def __init__(self, *, settings: Settings, db: Database, orchestrator: AgentOrchestrator,
                 pricing: PricingTable) -> None:
        self.settings = settings
        self.db = db
        self.orchestrator = orchestrator
        self.pricing = pricing

    # ------------------------------------------------------------------ conversations
    def _conversation(self, customer_id: str, conversation_id: str | None, session_id: str,
                      first_message: str, client_request_id: str) -> tuple[str, bool]:
        if conversation_id:
            with self.db.session() as s:
                conv = s.get(Conversation, conversation_id)
                if conv is None or conv.customer_id != customer_id:
                    raise NotFound("conversation not found")
                return conv.id, False
        # Deterministic id: a duplicate first turn (same customer and client_request_id) maps to the same
        # conversation instead of opening a second one that would bypass idempotency.
        new_id = str(uuid.uuid5(_CONVERSATION_NS, f"{customer_id}:{client_request_id}"))
        try:
            with self.db.session() as s:
                existing = s.get(Conversation, new_id)
                if existing is not None:
                    return existing.id, False
                s.add(Conversation(id=new_id, customer_id=customer_id, session_id=session_id,
                                   title=first_message[:60] or "New conversation"))
        except IntegrityError:  # a concurrent duplicate created it first
            return new_id, False
        return new_id, True

    def _history(self, conversation_id: str) -> tuple[list[str], IntentResult | None]:
        with self.db.session() as s:
            rows = s.scalars(select(Message).where(Message.conversation_id == conversation_id)
                             .order_by(Message.created_at.desc()).limit(8)).all()
        user_msgs = [m.content for m in reversed(rows) if m.role == "user"][-3:]
        previous = None
        for m in rows:  # newest first
            if m.role == "assistant" and m.response_json and m.response_json.get("intent_state"):
                st = m.response_json["intent_state"]
                try:
                    previous = IntentResult(Intent(st["intent"]), list(st.get("topics", [])),
                                            bool(st.get("wants_action")), float(st.get("confidence", 0)),
                                            st.get("product_mentioned"))
                except (KeyError, ValueError):
                    previous = None
                break
        return user_msgs, previous

    def _stored_turn(self, conversation_id: str, client_request_id: str) -> tuple[Message | None, Message | None]:
        with self.db.session() as s:
            rows = s.scalars(select(Message).where(Message.conversation_id == conversation_id,
                                                   Message.client_request_id == client_request_id)).all()
        user = next((m for m in rows if m.role == "user"), None)
        assistant = next((m for m in rows if m.role == "assistant"), None)
        return user, assistant

    def list_conversations(self, customer_id: str, limit: int = 20) -> list[dict]:
        with self.db.session() as s:
            rows = s.scalars(select(Conversation).where(Conversation.customer_id == customer_id)
                             .order_by(Conversation.updated_at.desc()).limit(limit)).all()
            return [{"conversation_id": c.id, "title": c.title, "created_at": c.created_at.isoformat(),
                     "updated_at": c.updated_at.isoformat()} for c in rows]

    def get_conversation(self, customer_id: str, conversation_id: str) -> dict:
        with self.db.session() as s:
            conv = s.get(Conversation, conversation_id)
            if conv is None or conv.customer_id != customer_id:
                raise NotFound("conversation not found")
            messages = s.scalars(select(Message).where(Message.conversation_id == conversation_id)
                                 .order_by(Message.created_at)).all()
            return {"conversation_id": conv.id, "title": conv.title,
                    "messages": [{"role": m.role, "content": m.content, "client_request_id": m.client_request_id,
                                  "trace_id": m.trace_id, "created_at": m.created_at.isoformat(),
                                  "response": (m.response_json or {}).get("customer_view")}
                                 for m in messages]}

    # ------------------------------------------------------------------ ask
    async def ask(self, *, customer_id: str, message: str, client_request_id: str | None = None,
                  conversation_id: str | None = None, session_id: str = "local",
                  sandbox: str | None = None, progress: Callable[[str], None] | None = None) -> AskResult:
        """`progress`, if given, is told the name of each pipeline stage as it starts (for SSE progress)."""
        text = clean_message(message, self.settings.max_message_chars)
        client_request_id = client_request_id or uuid.uuid4().hex
        if not _CLIENT_ID.match(client_request_id):
            raise InvalidInput("client_request_id must be 1-64 characters of [A-Za-z0-9._:-]")
        conv_id, _ = self._conversation(customer_id, conversation_id, session_id, text, client_request_id)

        user_msg, assistant_msg = self._stored_turn(conv_id, client_request_id)
        if user_msg is not None and user_msg.content != text:
            raise InvalidInput("client_request_id was already used for a different message")
        if assistant_msg is not None and assistant_msg.response_json:
            stored = assistant_msg.response_json
            return AskResult(stored["response"], stored["customer_view"], assistant_msg.trace_id or "", True)

        history, previous = self._history(conv_id)
        if user_msg is None:
            try:
                with self.db.session() as s:
                    s.add(Message(id=str(uuid.uuid4()), conversation_id=conv_id, role="user", content=text,
                                  client_request_id=client_request_id))
            except IntegrityError:
                # A concurrent duplicate of this turn stored the user message first. Carry on: the shared
                # idempotency key makes any ticket replay, and persistence below returns one final answer.
                pass

        outer = current_context()
        trace = TraceRecorder(client_request_id, listener=progress)
        ctx = RequestContext(correlation_id=outer.correlation_id if outer else uuid.uuid4().hex,
                             trace_id=trace.trace_id, conversation_id=conv_id, customer_id=customer_id,
                             idempotency_key=idempotency_key(conv_id, client_request_id), sandbox=sandbox)
        token = set_context(ctx)
        turn = TurnInput(customer_id=customer_id, message=text, conversation_id=conv_id,
                         request_id=client_request_id, previous_intent=previous, history=history)
        try:
            try:
                result = await asyncio.wait_for(self.orchestrator.handle(turn, trace),
                                                timeout=self.settings.request_deadline_s)
            except TimeoutError:
                trace.error("REQUEST_DEADLINE_EXCEEDED")
                result = self.orchestrator.fallback(turn, trace, status="temporary_failure", kind="verify_failed",
                                                    error="deadline")
        finally:
            reset_context(token)

        response_json = result.response.model_dump(mode="json")
        customer_view = result.response.customer_view()
        stored = self._persist(result, trace, turn, ctx, response_json, customer_view)
        if stored is not None:  # lost a race with a concurrent duplicate: everyone gets the stored answer
            return AskResult(stored.response_json["response"], stored.response_json["customer_view"],
                             stored.trace_id or "", True)
        return AskResult(response_json, customer_view, trace.trace_id, False)

    # ------------------------------------------------------------------ persistence
    def _persist(self, result: TurnResult, trace: TraceRecorder, turn: TurnInput, ctx: RequestContext,
                 response_json: dict, customer_view: dict) -> Message | None:
        """Persist trace + spans, then the assistant message. Returns the already-stored assistant message
        if a concurrent duplicate of this turn finished first (this run's trace is still kept)."""
        intent = result.intent
        intent_state = {"intent": intent.intent.value, "topics": intent.topics, "wants_action": intent.wants_action,
                        "confidence": intent.confidence, "product_mentioned": intent.product_mentioned}
        calls = trace.llm_calls
        cost = self.pricing.estimate([(c.model, c.input_tokens, c.output_tokens, c.usage_source)
                                      for c in calls if c.outcome == "ok" or c.input_tokens or c.output_tokens])
        summary = dict(result.details)
        summary["llm_calls"] = [redact(c.__dict__) for c in calls]
        summary["pricing_version"] = cost.pricing_version
        with self.db.session() as s:
            row = Trace(
                id=trace.trace_id, request_id=turn.request_id, conversation_id=turn.conversation_id,
                customer_id=turn.customer_id, environment=self.settings.app_env, sandbox=ctx.sandbox,
                query_preview=redact(turn.message[:200]), intent=intent.intent.value,
                behaviour=result.response.behaviour, status=result.response.status,
                model_mode=result.response.model_mode,
                models_used=sorted({f"{c.provider}:{c.model}" for c in calls}),
                prompt_versions={c.purpose: c.prompt_version for c in calls},
                tokens_in=trace.tokens_in, tokens_out=trace.tokens_out, usage_source=trace.usage_source(),
                cost_estimate=cost.amount, cost_note=cost.note[:200], latency_ms=round(trace.elapsed_ms(), 1),
                error_code=trace.errors[0] if trace.errors else None, fallback_used=trace.fallback_used,
                retries=trace.retries, validation_failures=trace.validation_failures,
                tool_calls=_jsonable(list(trace.tool_calls)), summary=_jsonable(summary))
            s.add(row)
            for sp in list(trace.spans):
                s.add(Span(trace_id=trace.trace_id, name=sp.name[:64], parent=sp.parent, start_ms=sp.start_ms,
                           duration_ms=sp.duration_ms, status=sp.status, attributes=_jsonable(sp.attributes)))
        try:
            with self.db.session() as s:
                s.add(Message(id=str(uuid.uuid4()), conversation_id=turn.conversation_id, role="assistant",
                              content=result.response.answer, intent=intent.intent.value,
                              client_request_id=turn.request_id, trace_id=trace.trace_id,
                              response_json={"response": response_json, "customer_view": customer_view,
                                             "intent_state": intent_state}))
                conv = s.get(Conversation, turn.conversation_id)
                if conv is not None:
                    conv.updated_at = utcnow()
        except IntegrityError:
            _, stored = self._stored_turn(turn.conversation_id, turn.request_id)
            if stored is None or not stored.response_json:  # pragma: no cover - constraint fired otherwise
                raise
            return stored
        return None


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set):
        return [_jsonable(v) for v in value]
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return str(value)
