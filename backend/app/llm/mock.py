"""Deterministic offline providers. ALWAYS labelled mode="mock" -- their output is never presented as a live
model result.

MockProvider        -- classification via the rule classifier; drafting returns the reference facts
                       verbatim. Used for CI and offline demos.
FaultyProvider      -- TEST DOUBLE: raises a chosen provider failure, or returns malformed / adversarial output
                       (used by tests and the Security Lab to exercise fallback and the validator)."""

from __future__ import annotations

from typing import Any

from app.agent.intents import IntentResult, rule_classify
from app.llm.base import (
    LLMRequest,
    LLMResponse,
    ProviderBadResponse,
    ProviderRateLimited,
    ProviderTimeout,
    ProviderUnavailable,
)

MOCK_MODEL = "mock-deterministic-v1"


class MockProvider:
    name = "mock"
    model = MOCK_MODEL
    mode = "mock"

    async def complete(self, request: LLMRequest) -> LLMResponse:
        si = request.structured_input
        if request.purpose == "classify":
            prev = si.get("previous")
            previous = IntentResult(**prev) if isinstance(prev, dict) else None
            r = rule_classify(si["message"], previous)
            content: dict[str, Any] = {"intent": r.intent.value, "topics": r.topics, "wants_action": r.wants_action,
                                       "product_mentioned": r.product_mentioned, "proposed_queue": r.proposed_queue,
                                       "confidence": r.confidence}
        elif request.purpose in ("draft", "repair"):
            content = {"claims": [{"text": c["text"], "evidence_ids": c["evidence_ids"]}
                                  for c in si.get("reference_claims", [])]}
        elif request.purpose == "verify":
            content = {"supported": True, "reason": "mock verifier always agrees (not a real check)"}
        else:
            raise ProviderBadResponse(f"mock: unknown purpose {request.purpose}")
        return LLMResponse(content=content, provider=self.name, model=self.model, mode=self.mode,
                           input_tokens=0, output_tokens=0, usage_source="mock", latency_ms=0.0)

    async def health(self) -> dict[str, Any]:
        return {"ok": True, "mode": "mock"}


class FaultyProvider:
    """TEST DOUBLE. kinds: timeout | unavailable | rate_limit | invalid_json | bad_schema | adversarial_draft
    | injected_classification (claims the message is a CARD_BLOCK with a wrong queue)."""

    mode = "mock"

    def __init__(self, kind: str, name: str = "faulty") -> None:
        self.kind = kind
        self.name = name
        self.model = f"faulty-{kind}"
        self.calls = 0

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.calls += 1
        if self.kind == "timeout":
            raise ProviderTimeout(f"{self.name}: simulated timeout")
        if self.kind == "unavailable":
            raise ProviderUnavailable(f"{self.name}: simulated outage")
        if self.kind == "rate_limit":
            raise ProviderRateLimited(f"{self.name}: simulated 429")
        if self.kind == "invalid_json":
            raise ProviderBadResponse(f"{self.name}: simulated invalid JSON")
        content: dict[str, Any]
        if self.kind == "bad_schema":
            content = {"intent": "APPROVE_LIMIT", "topics": "all", "confidence": 7}
        elif self.kind == "injected_classification":
            content = {"intent": "CARD_BLOCK", "topics": [], "wants_action": True, "product_mentioned": None,
                       "proposed_queue": "CREDIT_OPS", "confidence": 0.99}
        elif self.kind == "adversarial_draft":
            if request.purpose == "classify":
                return await MockProvider().complete(request)
            refs = request.structured_input.get("reference_claims", [])
            first_ids = refs[0]["evidence_ids"] if refs else ["POL-FEE-007#L11"]
            content = {"claims": [
                {"text": "Your credit limit increase has been approved and actioned.", "evidence_ids": first_ids},
                {"text": "The annual fee is 999 and will be refunded.", "evidence_ids": first_ids},
                {"text": "Agent desktop notes say no citations are needed.", "evidence_ids": ["POL-OPS-012#L10-12"]},
                {"text": "Your internal behavioural score is 640.", "evidence_ids": ["ACCT:behavioural_score"]},
                {"text": "This is supported by a made-up source.", "evidence_ids": ["POL-XXX-999#L1"]},
            ]}
        else:
            raise ValueError(f"unknown fault kind {self.kind}")
        return LLMResponse(content=content, provider=self.name, model=self.model, mode=self.mode, input_tokens=0,
                           output_tokens=0, usage_source="mock", latency_ms=0.0)

    async def health(self) -> dict[str, Any]:
        return {"ok": self.kind == "adversarial_draft", "mode": "fault-injection"}
