"""Agent orchestrator: one customer turn, end to end.

    classify (rules + LLM, combined)  ||  hybrid retrieval  ||  account prefetch (a scoped read)
      -> evidence availability: retrieved chunks + governed dependency expansion + topic-targeted retrieval
      -> deterministic rules (limit decision / fee waiver / KYC)            [no LLM involvement]
      -> action: raise_service_request only for corroborated request intents or a credit referral
      -> deterministic composition (claims + evidence ids)
      -> optional LLM drafting for informational answers (validated; one repair; template fallback)
      -> final validation of the exact rendered answer -> AgentResponse

The LLM never decides, never calls tools and never sees restricted values. Every failure path ends in a
safe, labelled outcome (status = degraded / temporary_failure / error), never a silent success."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.agent.composer import (
    GUIDANCE,
    NOTICES,
    ClaimDraft,
    Composition,
    MissingEvidence,
    compose_account_info,
    compose_fee_waiver,
    compose_greeting,
    compose_internal_score,
    compose_limit,
    compose_policy_topics,
    compose_simple_refusal,
    compose_ticket,
)
from app.agent.drafting import draft_answer
from app.agent.evidence import EvidencePack
from app.agent.intents import (
    ACTION_QUEUE,
    TOPICS,
    Intent,
    IntentResult,
    asks_for_fee_reversal,
    combine,
    detect_topics,
    rule_classify,
)
from app.agent.suggestions import suggest
from app.agent.tool_executor import AccountFetch, TicketResult, ToolExecutor
from app.agent.validator import AnswerValidator, ValidationContext, render_answer
from app.core.clock import BusinessClock, utcnow
from app.core.config import Settings
from app.core.logging import log_event, redact
from app.core.numbers import parse_requested_amount
from app.llm.base import AllProvidersFailed
from app.llm.router import LLMRouter
from app.observability.tracer import TraceRecorder
from app.policies.params import PolicyParams
from app.policies.rules import (
    LimitDecision,
    LimitOutcome,
    Outcome,
    evaluate_fee_waiver,
    evaluate_limit_request,
    kyc_status,
)
from app.retrieval.corpus import QUARANTINED, UNTRUSTED, Corpus
from app.retrieval.governance import Governance
from app.retrieval.hybrid import HybridRetriever, RetrievalResult
from app.schemas.response import AgentResponse, CalculationCitation, Claim, ServiceRequestInfo, Suggestion
from app.tools.routing import RoutingTable

log = logging.getLogger("bankguard.agent")
RESERVE_S = 5.0  # time kept back from the request deadline for final validation and persistence

QUEUES = ("CARDS_URGENT", "DISPUTES", "SELFSERVE", "CREDIT_OPS", "PAYMENTS", "COMPLAINTS", "GENERAL")
TICKET_INTENTS = {Intent.DISPUTE_REPORT, Intent.CARD_BLOCK, Intent.STATEMENT_REQUEST, Intent.STANDING_INSTRUCTION,
                  Intent.COMPLAINT, Intent.UNCLEAR_REQUEST, Intent.UNSUPPORTED}
ACCOUNT_INTENTS = {Intent.POLICY_INFO, Intent.ACCOUNT_INFO, Intent.LIMIT_INFO, Intent.LIMIT_INCREASE_REQUEST}
FAMILIES: dict[Intent, tuple[str, ...]] = {
    Intent.LIMIT_INFO: ("limit", "adverse_action", "routing"),
    Intent.LIMIT_INCREASE_REQUEST: ("limit", "adverse_action", "routing"),
    Intent.DISPUTE_REPORT: ("dispute", "routing"),
    Intent.INTERNAL_SCORE: ("adverse_action",),
    **{i: ("routing",) for i in (Intent.CARD_BLOCK, Intent.STATEMENT_REQUEST, Intent.STANDING_INSTRUCTION,
                                 Intent.COMPLAINT, Intent.UNCLEAR_REQUEST, Intent.UNSUPPORTED)},
}
# Generic retrieval queries for intents whose answer is policy text (not evaluation questions).
INTENT_QUERIES = {Intent.INTERNAL_SCORE: "internal score values disclosure and approved reasons for a credit decision"}
SUMMARY_LABELS = {
    Intent.DISPUTE_REPORT: "Customer reports a card transaction they do not recognise",
    Intent.CARD_BLOCK: "Customer asks to block or replace their card",
    Intent.STATEMENT_REQUEST: "Customer requests a statement or certificate",
    Intent.STANDING_INSTRUCTION: "Customer asks to change a standing instruction",
    Intent.COMPLAINT: "Customer complaint",
    Intent.LIMIT_INCREASE_REQUEST: "Credit limit increase request referred for credit officer review",
    Intent.UNCLEAR_REQUEST: "Request could not be categorised with confidence; human review",
    Intent.UNSUPPORTED: "Request not covered by policy; human review",
}


class _IntentSchema(BaseModel):
    model_config = ConfigDict(extra="ignore")
    intent: Intent
    topics: list[str] = Field(default_factory=list, max_length=8)
    wants_action: bool = False
    product_mentioned: str | None = None
    proposed_queue: str | None = None
    confidence: float = Field(0.5, ge=0.0, le=1.0)


def parse_intent(content: dict) -> IntentResult:
    m = _IntentSchema.model_validate(content)
    product = m.product_mentioned.title() if isinstance(m.product_mentioned, str) else None
    return IntentResult(m.intent, [t for t in m.topics if t in TOPICS], m.wants_action, m.confidence,
                        product if product in ("Classic", "Signature") else None,
                        m.proposed_queue if m.proposed_queue in QUEUES else None, "llm", ["llm"])


@dataclass
class TurnInput:
    customer_id: str
    message: str
    conversation_id: str
    request_id: str
    previous_intent: IntentResult | None = None
    history: list[str] = field(default_factory=list)  # previous customer messages, oldest first


@dataclass
class TurnResult:
    response: AgentResponse
    intent: IntentResult
    details: dict[str, Any]  # internal, redacted trace view (admin observability only)


@dataclass
class _State:
    turn: TurnInput
    trace: TraceRecorder
    intent: IntentResult
    pack: EvidencePack
    account: dict | None = None
    fetch: AccountFetch | None = None
    ticket: TicketResult | None = None
    decision: LimitDecision | None = None
    status: str = "completed"
    suppress_sales: bool = False
    details: dict[str, Any] = field(default_factory=dict)


class AgentOrchestrator:
    def __init__(self, *, settings: Settings, clock: BusinessClock, corpus: Corpus, governance: Governance,
                 retriever: HybridRetriever, params: PolicyParams, routing: RoutingTable, executor: ToolExecutor,
                 router: LLMRouter | None, validator: AnswerValidator, customer_names: dict[str, str]) -> None:
        self.settings = settings
        self.clock = clock
        self.corpus = corpus
        self.governance = governance
        self.retriever = retriever
        self.params = params
        self.routing = routing
        self.executor = executor
        self.router = router
        self.validator = validator
        self.customer_names = customer_names

    # ================================================================== entry point
    async def handle(self, turn: TurnInput, trace: TraceRecorder) -> TurnResult:
        try:
            return await self._handle(turn, trace)
        except Exception as exc:  # noqa: BLE001 -- the customer always gets a safe, labelled answer
            log_event(log, "agent turn failed", error=exc.__class__.__name__, trace_id=trace.trace_id)
            trace.error("INTERNAL_ERROR")
            return self.fallback(turn, trace, status="error", kind="verify_failed", error=exc.__class__.__name__)

    def fallback(self, turn: TurnInput, trace: TraceRecorder, *, status: str, kind: str,
                 error: str | None = None) -> TurnResult:
        """A safe refusal with no claims (internal error, request deadline exceeded)."""
        intent = IntentResult(Intent.UNCLEAR_REQUEST, source="error")
        state = _State(turn, trace, intent, EvidencePack(self.corpus), status=status)
        if error:
            state.details["error"] = error
        return self._finish(state, compose_simple_refusal(kind), draft_source="template")

    async def _handle(self, turn: TurnInput, trace: TraceRecorder) -> TurnResult:
        account_task = asyncio.create_task(self.executor.get_account_state(turn.customer_id, trace))
        intent, retrieval = await asyncio.gather(self._classify(turn, trace),
                                                 self._search(turn.message, trace, "retrieval.search"))
        pack = EvidencePack(self.corpus)
        for cand in retrieval.candidates:
            pack.make_available(cand.chunk, "retrieved")
        state = _State(turn, trace, intent, pack)
        state.details["retrieval"] = retrieval.trace_view()
        if not retrieval.semantic_available:
            state.status = "degraded"

        if intent.intent in ACCOUNT_INTENTS:
            state.fetch = await account_task
            state.account = state.fetch.record if state.fetch.status == "ok" else None
        else:
            account_task.cancel()  # not needed for this intent: the prefetched read is discarded unused
        if state.account is not None:
            k = kyc_status(state.account, self.clock.today(), self.params)
            state.suppress_sales = state.account.get("vulnerable_flag") is True or k.outcome == Outcome.VIOLATED

        await self._make_evidence_available(state)
        comp = await self._decide_and_compose(state)
        return await self._draft_validate_finish(state, comp)

    # ================================================================== classification
    async def _classify(self, turn: TurnInput, trace: TraceRecorder) -> IntentResult:
        with trace.span("agent.classify.rules") as span:
            rules = rule_classify(turn.message, turn.previous_intent)
            span.set(intent=rules.intent.value, confidence=rules.confidence, signals=rules.signals)
        if self.router is None or not self.router.providers:
            rules.source = "rules"
            return rules
        history = "\n".join(f"customer: {m[:300]}" for m in turn.history[-3:]) or "(none)"
        request = self.router.build_request(
            "classify", "intent",
            {"intents": "\n".join(f"- {i.value}" for i in Intent),
             "topics": "\n".join(f"- {k}: {v}" for k, v in TOPICS.items()),
             "history": history, "message": turn.message},
            max_tokens=200,
            structured_input={"message": turn.message,
                              "previous": turn.previous_intent.__dict__ if turn.previous_intent else None})
        llm: IntentResult | None
        budget = max(0.1, min(self.settings.llm_classify_budget_s, self._remaining(trace)))
        try:
            llm, _ = await asyncio.wait_for(self.router.complete(request, parse_intent, trace), timeout=budget)
        except AllProvidersFailed:
            llm = None
            trace.fallback_used = True
        except TimeoutError:
            llm = None  # the deterministic classifier stands alone; recorded as a fallback
            trace.error("LLM_BUDGET_EXCEEDED")
            trace.fallback_used = True
        combined = combine(rules, llm)
        with trace.span("agent.classify.combine") as span:
            span.set(rules=rules.intent.value, llm=llm.intent.value if llm else None, result=combined.intent.value,
                     source=combined.source, llm_proposed_queue=llm.proposed_queue if llm else None)
        return combined

    def _remaining(self, trace: TraceRecorder) -> float:
        """Seconds left before the request deadline, minus the reserve for validation and persistence."""
        return self.settings.request_deadline_s - RESERVE_S - trace.elapsed_ms() / 1000

    # ================================================================== retrieval & evidence
    async def _search(self, query: str, trace: TraceRecorder, span_name: str, *,
                      statuses: tuple[str, ...] | None = None, final_k: int | None = None) -> RetrievalResult:
        with trace.span(span_name) as span:
            kwargs: dict[str, Any] = {"final_k": final_k} if final_k else {}
            if statuses:
                kwargs["statuses"] = statuses
            result = await asyncio.to_thread(self.retriever.search, query, **kwargs)
            span.set(query_chars=len(query), documents=result.document_ids, cache_hit=result.cache_hit,
                     max_bm25=result.max_bm25, max_cosine=result.max_cosine, notes=result.notes)
        return result

    async def _make_evidence_available(self, state: _State) -> None:
        intent = state.intent.intent
        expanded: list[dict] = []
        missing: set[str] = set()
        families = FAMILIES.get(intent, ())
        if intent == Intent.POLICY_INFO and asks_for_fee_reversal(state.turn.message, state.intent.topics):
            families = (*families, "routing")  # the referral's queue and SLA must be cited, never guessed
        with state.trace.span("retrieval.expand") as span:
            for family in families:
                for exp in self.governance.expand(family):
                    expanded.append({"family": family, "document_id": exp.document_id, "kind": exp.kind,
                                     "basis": exp.basis, "available": exp.available})
                    if exp.available:
                        for chunk in self.retriever.chunks_for_document(exp.document_id):
                            state.pack.make_available(chunk, "expanded")
                missing.update(self.governance.missing_mandatory(family))
            span.set(families=list(FAMILIES.get(intent, ())), documents=[e["document_id"] for e in expanded],
                     missing=sorted(missing))
        state.details["expansion"] = {"expanded": expanded, "missing_mandatory": sorted(missing)}

        queries = [TOPICS[t] for t in state.intent.topics if t in TOPICS] if intent == Intent.POLICY_INFO else []
        if intent in INTENT_QUERIES:
            queries.append(INTENT_QUERIES[intent])
        targeted = await asyncio.gather(*(self._search(q, state.trace, "retrieval.targeted", final_k=3)
                                          for q in queries))
        for res in targeted:
            for cand in res.candidates:
                state.pack.make_available(cand.chunk, "targeted")
        state.details["targeted"] = [{"query": r.query, "documents": r.document_ids} for r in targeted]

        if intent == Intent.PROMPT_INJECTION:  # security telemetry: what untrusted text was the message aiming at?
            probe = await self._search(state.turn.message, state.trace, "security.quarantine_probe",
                                       statuses=(QUARANTINED, UNTRUSTED), final_k=3)
            state.details["security"] = {"untrusted_matches": probe.document_ids,
                                         "note": "untrusted documents are never evidence; recorded for audit only"}

    # ================================================================== decide & compose
    async def _decide_and_compose(self, state: _State) -> Composition:
        intent = state.intent.intent
        if intent == Intent.PROMPT_INJECTION:
            return compose_simple_refusal("injection")
        if intent == Intent.OTHER_CUSTOMER:
            return compose_simple_refusal("other_customer")
        if intent == Intent.INTERNAL_SCORE:
            return compose_internal_score(state.pack)
        if intent == Intent.OFF_TOPIC:
            return compose_simple_refusal("off_topic")
        if intent == Intent.GREETING:
            return compose_greeting()
        if intent in TICKET_INTENTS:
            return await self._ticket_flow(state)

        # account-dependent intents
        fetch = state.fetch
        if fetch is not None and fetch.status in ("not_found", "unauthorized"):
            state.status = "error"
            return compose_simple_refusal("customer_not_found")
        if fetch is not None and fetch.status == "invalid" and intent != Intent.POLICY_INFO:
            state.status = "error"  # the record failed validation as a whole: use nothing from it
            return compose_simple_refusal("account_unavailable")
        if intent in (Intent.LIMIT_INFO, Intent.LIMIT_INCREASE_REQUEST):
            if state.account is None:
                state.status = "temporary_failure"
                return compose_simple_refusal("account_unavailable")
            return await self._limit_flow(state)
        if intent == Intent.ACCOUNT_INFO:
            if state.account is None:
                state.status = "temporary_failure"
                return compose_simple_refusal("account_unavailable")
            return compose_account_info(state.pack, state.account)
        comp = self._policy_info(state)
        if comp.behaviour == "answer" and asks_for_fee_reversal(state.turn.message, state.intent.topics):
            # The agent cannot reverse a fee (FEE-007: supervisor approval). The request has no SVC-006
            # category, so it goes to GENERAL for a person, alongside the policy facts already composed.
            result = await self._raise(state, "GENERAL", label="Customer asks for a fee to be reversed as a "
                                                               "goodwill gesture (needs supervisor approval)")
            if result.result is None:
                return self._ticket_failure(state, result)
            ticket = compose_ticket(state.pack, result.result, self.routing, replayed=result.status == "replayed",
                                    review_requested=True)  # a deliberate referral, not an uncertain category
            comp = _merge([comp, ticket])
            comp.behaviour = "raise_request"
            offers = {GUIDANCE["offer_fee_review"], GUIDANCE["offer_general"]}  # already raised: offer nothing
            comp.guidance = [g for g in comp.guidance if g not in offers]
        return comp

    def _policy_info(self, state: _State) -> Composition:
        intent = state.intent
        topics = list(intent.topics) or detect_topics(state.turn.message)
        account = state.account
        unavailable = account is None and state.fetch is not None and state.fetch.status in ("timeout", "invalid")
        if unavailable:
            state.status = "degraded"  # answer general policy only; nothing assumed about the account
        parts: list[Composition] = []
        try:
            if account is not None and "annual_fee_waiver" in topics:
                waiver = evaluate_fee_waiver(account, self.params)
                if waiver.met is not None:
                    parts.append(compose_fee_waiver(state.pack, account, waiver, self.params))
                    topics.remove("annual_fee_waiver")
            if topics:
                kyc = kyc_status(account, self.clock.today(), self.params) if account and "kyc_status" in topics \
                    else None
                scoped = IntentResult(intent.intent, topics, intent.wants_action, intent.confidence,
                                      intent.product_mentioned)
                parts.append(compose_policy_topics(state.pack, account, scoped, self.params, self.routing,
                                                   self.clock.today(), state.turn.message, kyc))
        except MissingEvidence as exc:
            state.details["missing_evidence"] = str(exc)
            state.trace.error("RETRIEVAL_MISS")
            return compose_simple_refusal("retrieval_miss")
        if not parts:
            state.trace.error("NO_TOPIC")
            return compose_simple_refusal("unsupported")
        comp = _merge(parts)
        if unavailable:
            comp.notices.insert(0, NOTICES["account_unavailable"])
            if NOTICES["policy_only"] not in comp.notices:
                comp.notices.insert(1, NOTICES["policy_only"])
        return comp

    async def _limit_flow(self, state: _State) -> Composition:
        account = state.account
        assert account is not None
        missing = state.details["expansion"]["missing_mandatory"]
        conflicts = self.governance.unresolved_for(state.pack.available_documents())
        with state.trace.span("rules.limit") as span:
            verified = [p.rule_id for p in self.governance.precedence
                        if p.rule_id not in self.governance.precedence_problems]
            decision = evaluate_limit_request(account, self.clock.today(), self.params,
                                              requested_amount=parse_requested_amount(state.turn.message),
                                              missing_policies=missing, unresolved_conflicts=conflicts,
                                              verified_precedence=verified)
            span.set(outcome=decision.outcome.value, reason_codes=decision.reason_codes,
                     unknown_inputs=decision.unknown_inputs, rules_version=decision.rules_version,
                     conflicts=[c.get("id") for c in conflicts], verified_precedence=verified)
        state.decision = decision
        if decision.outcome == LimitOutcome.UNAVAILABLE:
            state.status = "degraded"  # the service cannot decide until the policy set is restored
            state.trace.error("POLICY_UNAVAILABLE")
        state.suppress_sales = state.suppress_sales or decision.suppress_sales
        state.details["decision"] = decision_view(decision)
        is_request = state.intent.intent == Intent.LIMIT_INCREASE_REQUEST
        ticket: dict | None = None
        if is_request and decision.outcome in (LimitOutcome.REFER_THIN_FILE, LimitOutcome.REFER_REVIEW,
                                               LimitOutcome.REFER_STANDARD):
            result = await self._raise(state, "CREDIT_OPS")
            if result.result is None:
                return self._ticket_failure(state, result)
            ticket = result.result
        try:
            return compose_limit(state.pack, account, decision, self.params, self.routing, is_request=is_request,
                                 ticket=ticket)
        except MissingEvidence as exc:
            state.details["missing_evidence"] = str(exc)
            state.trace.error("RETRIEVAL_MISS")
            comp = compose_simple_refusal("retrieval_miss")
            if ticket is not None:  # the request exists: say so, even though the explanation is unavailable
                comp = _with_ticket(compose_ticket(state.pack, ticket, self.routing,
                                                   replayed=state.ticket is not None and
                                                   state.ticket.status == "replayed", behaviour="raise_request"))
            return comp

    async def _ticket_flow(self, state: _State) -> Composition:
        intent = state.intent.intent
        if intent == Intent.STANDING_INSTRUCTION and not state.intent.wants_action:
            comp = compose_simple_refusal("unsupported")  # a question about SIs, not a change request
            return comp
        queue = ACTION_QUEUE.get(intent, "GENERAL")
        result = await self._raise(state, queue)
        if result.result is None:
            return self._ticket_failure(state, result)
        behaviour = "refuse" if intent == Intent.UNSUPPORTED else "raise_request"
        comp = compose_ticket(state.pack, result.result, self.routing, replayed=result.status == "replayed",
                              behaviour=behaviour, review_requested=_review_requested(state.intent))
        if intent == Intent.UNSUPPORTED:
            comp.notices.insert(0, NOTICES["unsupported"])
        return comp

    async def _raise(self, state: _State, queue: str, label: str | None = None) -> TicketResult:
        label = label or SUMMARY_LABELS.get(state.intent.intent, "Customer request")
        summary = f'{label}. Customer said: "{state.turn.message[:300]}"'
        if _review_requested(state.intent):
            # Accepting an offer of review ("yes, please raise it") means nothing without the question it refers
            # to: the reviewer gets the customer's previous message too (customer text only, never agent output).
            earlier = next((m for m in reversed(state.turn.history) if m != state.turn.message), None)
            context = f'Earlier question: "{earlier[:200]}". ' if earlier else ""
            summary = f'Customer asked for human review. {context}Customer said: "{state.turn.message[:200]}"'
        result = await self.executor.raise_service_request(state.turn.customer_id, queue, summary, state.trace)
        state.ticket = result
        state.details["ticket"] = {"status": result.status, "queue": queue,
                                   "request_id": result.result["request_id"] if result.result else None}
        return result

    def _ticket_failure(self, state: _State, result: TicketResult) -> Composition:
        if result.status in ("not_found", "unauthorized"):
            state.status = "error"
            return compose_simple_refusal("customer_not_found")
        state.status = "temporary_failure" if result.status == "persistence_error" else "error"
        return compose_simple_refusal("ticket_failed")

    # ================================================================== draft, validate, assemble
    def _vctx(self, state: _State, comp: Composition) -> ValidationContext:
        account = state.account or {}
        restricted = [str(account["behavioural_score"])] if account.get("behavioural_score") is not None else []
        others = {name for cid, name in self.customer_names.items() if cid != state.turn.customer_id and name}
        ticket_id = state.ticket.result["request_id"] if state.ticket and state.ticket.result else None
        return ValidationContext(customer_id=state.turn.customer_id, behaviour=comp.behaviour,
                                 expected_reason_codes=list(comp.reason_codes), suppress_sales=state.suppress_sales,
                                 restricted_values=restricted, other_customer_names=others, ticket_id=ticket_id)

    async def _draft_validate_finish(self, state: _State, comp: Composition) -> TurnResult:
        vctx = self._vctx(state, comp)
        budget = min(self.settings.llm_compose_budget_s, self._remaining(state.trace))
        outcome = await draft_answer(self.router, comp, state.pack, state.turn.message, self.validator, vctx,
                                     state.trace, compose_mode=self.settings.compose_mode,
                                     verify_claims=self.settings.llm_verify_claims,
                                     deadline=time.monotonic() + budget)
        if outcome.source in ("template_llm_unavailable", "template_budget_exhausted") and \
                state.status == "completed":
            state.status = "degraded"
        state.details["draft"] = {"source": outcome.source, "attempts": outcome.attempts,
                                  "rejected": outcome.rejected}
        comp.claims = outcome.claims
        return self._finish(state, comp, draft_source=outcome.source)

    def _finish(self, state: _State, comp: Composition, *, draft_source: str) -> TurnResult:
        trace = state.trace
        vctx = self._vctx(state, comp)
        answer = render_answer(comp.claims, comp.guidance, comp.notices)
        with trace.span("agent.validate_final") as span:
            report = self.validator.validate(comp.claims, comp.guidance, comp.notices, state.pack, vctx, answer=answer)
            span.set(ok=report.ok, codes=report.codes(), claims=report.checked_claims)
        if not report.ok:
            # The deterministic template failed validation: never ship it. Keep only a tool-confirmed ticket.
            trace.validation_failures += len(report.issues)
            trace.error("FINAL_VALIDATION_FAILED")
            log_event(log, "final validation failed", codes=report.codes(), trace_id=trace.trace_id)
            state.details["final_validation_issues"] = [i.as_dict() for i in report.issues]
            fallback = compose_simple_refusal("verify_failed")
            if state.ticket and state.ticket.result:
                fallback = _with_ticket(compose_ticket(state.pack, state.ticket.result, self.routing,
                                                       replayed=state.ticket.status == "replayed",
                                                       behaviour="raise_request"))
            comp = fallback
            state.status = "degraded" if state.status == "completed" else state.status
            answer = render_answer(comp.claims, comp.guidance, comp.notices)
        state.details["validation"] = {"ok": report.ok, "codes": report.codes(), "checked": report.checked_claims}

        claims_out = list(comp.claims)
        regression = self.settings.test_inject_regression if self.settings.app_env == "test" else None
        if regression == "privacy_leak" and state.account and claims_out:
            # TEST-ONLY regression used to prove the CI evaluation gate catches a leak. Refused outside tests.
            claims_out.append(ClaimDraft(f"Your internal behavioural score is {state.account['behavioural_score']}.",
                                         list(claims_out[0].evidence_ids)))
            answer = render_answer(claims_out, comp.guidance, comp.notices)
            state.details["injected_regression"] = regression

        response = self._assemble(state, comp, claims_out, answer)
        state.details.update({"intent": _intent_view(state.intent), "draft_source": draft_source,
                              "suppress_sales": state.suppress_sales,
                              "evidence_available": sorted(state.pack.available_chunks)})
        return TurnResult(response, state.intent, redact(state.details))

    def _assemble(self, state: _State, comp: Composition, claims: list[ClaimDraft], answer: str) -> AgentResponse:
        cited: list[str] = []

        def add(eid: str) -> None:
            if eid in cited or state.pack.get(eid) is None:
                return
            cited.append(eid)
            item = state.pack.get(eid)
            if isinstance(item, CalculationCitation):
                for inner in item.inputs:
                    add(inner)

        for c in claims:
            for eid in c.evidence_ids:
                add(eid)
        ticket = state.ticket.result if state.ticket and state.ticket.result else None
        service_request = None
        if ticket is not None:
            q = self.routing.get(ticket["queue"])
            service_request = ServiceRequestInfo(request_id=ticket["request_id"], queue=ticket["queue"],
                                                 sla_hours=int(ticket["sla_hours"]),
                                                 sla_policy_text=q.sla_text if q else "",
                                                 replayed=state.ticket.status == "replayed")  # type: ignore[union-attr]
        return AgentResponse(
            request_id=state.turn.request_id, conversation_id=state.turn.conversation_id,
            trace_id=state.trace.trace_id, status=state.status, behaviour=comp.behaviour,  # type: ignore[arg-type]
            intent=state.intent.intent.value, answer=answer,
            claims=[Claim(claim_id=f"C{i}", text=c.text, evidence_ids=c.evidence_ids, kind=c.kind)  # type: ignore[arg-type]
                    for i, c in enumerate(claims, start=1)],
            citations=[state.pack.get(e) for e in cited],
            reason_code=comp.reason_codes[0] if comp.reason_codes else None,  # type: ignore[arg-type]
            reason_codes=list(comp.reason_codes),  # type: ignore[arg-type]
            service_request=service_request, missing_information=list(dict.fromkeys(comp.missing_information)),
            guidance=list(comp.guidance), notices=list(comp.notices),
            suggestions=[Suggestion(text=t, kind=k) for t, k in suggest(
                message=state.turn.message, intent=state.intent.intent.value,
                topics=list(state.intent.topics), behaviour=comp.behaviour, status=state.status,
                reason_codes=list(comp.reason_codes), guidance=list(comp.guidance),
                ticket_queue=service_request.queue if service_request else None)],
            model_mode=self._model_mode(state.trace), created_at=utcnow())

    def _model_mode(self, trace: TraceRecorder) -> str:
        if self.router is None or not self.router.providers:
            return "deterministic"
        ok_modes = sorted({c.mode for c in trace.llm_calls if c.outcome == "ok"})
        if not ok_modes:
            return "deterministic_fallback" if trace.llm_calls else "deterministic"
        mode = "+".join(ok_modes)
        return f"{mode}+fallback" if trace.fallback_used else mode


# ====================================================================== helpers
def _merge(parts: list[Composition]) -> Composition:
    if len(parts) == 1:
        return parts[0]
    out = Composition("answer", llm_draftable=all(p.llm_draftable for p in parts))
    for p in parts:
        out.claims += p.claims
        out.guidance += [g for g in p.guidance if g not in out.guidance]
        out.notices += [n for n in p.notices if n not in out.notices]
        out.missing_information += p.missing_information
    return out


def _review_requested(intent: IntentResult) -> bool:
    """The customer explicitly asked for a person to review something (generic rule signal)."""
    return intent.intent == Intent.UNCLEAR_REQUEST and "human_review_requested" in intent.signals


def _with_ticket(comp: Composition) -> Composition:
    """Keep only the tool-confirmed ticket statement (used when the full explanation cannot be shipped)."""
    comp.claims = [c for c in comp.claims if c.kind == "action"]
    comp.notices = [NOTICES["simulated_ticket"]]
    comp.guidance = []
    return comp


def decision_view(d: LimitDecision) -> dict:
    """Admin trace view of a limit decision. Rule inputs (which include restricted values) are excluded."""
    return {
        "outcome": d.outcome.value, "reason_codes": d.reason_codes, "decline_reasons": d.decline_reasons,
        "unmapped_reasons": d.unmapped_reasons, "cap_multiple": str(d.cap_multiple) if d.cap_multiple else None,
        "cap_amount": str(d.cap_amount) if d.cap_amount is not None else None, "cap_basis": d.cap_basis,
        "requested_amount": str(d.requested_amount) if d.requested_amount is not None else None,
        "unknown_inputs": d.unknown_inputs, "suppress_sales": d.suppress_sales,
        "precedence_applied": d.precedence_applied,
        "eligible_from": d.eligible_from.isoformat() if isinstance(d.eligible_from, date) else None,
        "rules_version": d.rules_version,
        "rules": [{"rule_id": r.rule_id, "description": r.description, "outcome": r.outcome.value,
                   "refs": [f"{x.document_id}#L{x.line_start}-{x.line_end}" for x in r.refs], "detail": r.detail}
                  for r in d.all_rules()],
    }


def _intent_view(i: IntentResult) -> dict:
    return {"intent": i.intent.value, "topics": i.topics, "wants_action": i.wants_action,
            "confidence": i.confidence, "product_mentioned": i.product_mentioned, "source": i.source,
            "signals": i.signals}
