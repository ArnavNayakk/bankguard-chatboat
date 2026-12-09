"""LLM drafting for informational answers: draft -> validate -> (one repair -> validate) -> template fallback.

Only compositions marked `llm_draftable` (behaviour "answer", no decision, no action) are ever drafted by a
model. Declines, refusals and ticket confirmations always use the deterministic templates.

The model sees only the evidence texts (policy quotes, non-restricted account values, calculations) and the
verified reference statements, each with its evidence id; it may rephrase but every claim is re-validated
deterministically. A draft must also cover every piece of evidence the reference answer used, so a model
cannot silently drop the key figure (e.g. the shortfall) from the answer."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field

from app.agent.composer import ClaimDraft, Composition
from app.agent.evidence import EvidencePack
from app.agent.validator import AnswerValidator, Issue, ValidationContext, ValidationReport
from app.llm.base import AllProvidersFailed
from app.llm.router import LLMRouter
from app.observability.tracer import TraceRecorder


class _DraftClaim(BaseModel):
    model_config = ConfigDict(extra="ignore")
    text: str = Field(min_length=1, max_length=600)
    evidence_ids: list[str] = Field(min_length=1, max_length=8)


class _Draft(BaseModel):
    model_config = ConfigDict(extra="ignore")
    claims: list[_DraftClaim] = Field(min_length=1, max_length=10)


class _Verdict(BaseModel):
    model_config = ConfigDict(extra="ignore")
    supported: bool
    reason: str = ""


MIN_ATTEMPT_S = 2.0  # do not start a model call with less time than this left in the budget


@dataclass
class DraftOutcome:
    claims: list[ClaimDraft]
    source: str  # template | llm | llm_repaired | template_fallback | template_llm_unavailable
    #              | template_budget_exhausted
    attempts: int = 0
    rejected: list[list[dict]] = field(default_factory=list)  # issues of each rejected draft (trace only)


def _facts_block(comp: Composition, pack: EvidencePack) -> str:
    ids = list(dict.fromkeys(e for c in comp.claims for e in c.evidence_ids))
    lines = ["Evidence:"]
    lines += [f"[{eid}] {pack.texts.get(eid, '')}" for eid in ids]
    lines.append("Verified statements (rephrase if helpful; keep their numbers, dates and evidence ids):")
    lines += [f"- {c.text} {{{', '.join(c.evidence_ids)}}}" for c in comp.claims]
    return "\n".join(lines)


def _to_claims(draft: _Draft) -> list[ClaimDraft]:
    out = []
    for c in draft.claims:
        ids = [e.strip() for e in c.evidence_ids if isinstance(e, str) and e.strip()]
        kind = "calculation" if any(e.startswith("CALC:") for e in ids) else "fact"
        out.append(ClaimDraft(c.text.strip(), ids, kind))
    return out


def _coverage(claims: list[ClaimDraft], comp: Composition) -> list[Issue]:
    required = {e for c in comp.claims if c.required for e in c.evidence_ids}
    cited = {e for c in claims for e in c.evidence_ids}
    missing = sorted(required - cited)
    return [Issue("INCOMPLETE", None, f"draft omits evidence {missing}")] if missing else []


async def draft_answer(router: LLMRouter | None, comp: Composition, pack: EvidencePack, question: str,
                       validator: AnswerValidator, vctx: ValidationContext, trace: TraceRecorder, *,
                       compose_mode: str = "llm_draft", verify_claims: bool = False,
                       max_claims: int = 8, deadline: float | None = None) -> DraftOutcome:
    """`deadline` is a time.monotonic() instant; drafting never runs past it (template fallback instead)."""
    template = DraftOutcome(list(comp.claims), "template")
    if not comp.llm_draftable or not comp.claims or compose_mode != "llm_draft" or router is None \
            or not router.providers:
        return template

    scoped = ValidationContext(**{**vctx.__dict__, "allowed_evidence": comp.relevant_ids})
    facts = _facts_block(comp, pack)
    reference = [{"text": c.text, "evidence_ids": c.evidence_ids} for c in comp.claims]
    feedback = ""
    outcome = DraftOutcome([], "template_fallback")
    for attempt, purpose in enumerate(("draft", "repair"), start=1):
        outcome.attempts = attempt
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining < MIN_ATTEMPT_S:
            trace.error("LLM_BUDGET_EXCEEDED")
            trace.fallback_used = True
            return DraftOutcome(list(comp.claims), "template_budget_exhausted", attempt - 1, outcome.rejected)
        request = router.build_request(
            purpose, "compose",
            {"question": question, "facts": facts, "feedback": feedback, "max_claims": str(max_claims)},
            max_tokens=700, structured_input={"reference_claims": reference})
        try:
            with trace.span(f"agent.{purpose}", attempt=attempt):
                parsed, _ = await asyncio.wait_for(router.complete(request, _Draft.model_validate, trace),
                                                   timeout=remaining)
        except AllProvidersFailed:
            trace.fallback_used = True
            return DraftOutcome(list(comp.claims), "template_llm_unavailable", attempt, outcome.rejected)
        except TimeoutError:
            trace.error("LLM_BUDGET_EXCEEDED")
            trace.fallback_used = True
            return DraftOutcome(list(comp.claims), "template_budget_exhausted", attempt, outcome.rejected)
        claims = _to_claims(parsed)
        with trace.span("agent.validate_draft", attempt=attempt) as span:
            report: ValidationReport = validator.validate(claims, comp.guidance, comp.notices, pack, scoped)
            issues = report.issues + _coverage(claims, comp)
            if not issues and verify_claims:
                left = None if deadline is None else max(0.1, deadline - time.monotonic())
                try:
                    issues += await asyncio.wait_for(_verify(router, claims, pack, trace), timeout=left)
                except TimeoutError:
                    issues.append(Issue("VERIFIER_UNAVAILABLE", None, "verifier exceeded its time budget"))
            span.set(ok=not issues, codes=sorted({i.code for i in issues}))
        if not issues:
            return DraftOutcome(claims, "llm" if attempt == 1 else "llm_repaired", attempt, outcome.rejected)
        trace.validation_failures += len(issues)
        outcome.rejected.append([i.as_dict() for i in issues])
        feedback = ("\nYour previous draft was rejected for these reasons. Fix them and use only the evidence "
                    "above:\n" + "\n".join(f"- {i.code}: {i.message}" for i in issues[:10]) + "\n")
    # Not a provider fallback (the model answered); the rejection is recorded as validation failures and in
    # the draft source, so `fallback_used` keeps meaning "a model/provider failure was absorbed".
    return DraftOutcome(list(comp.claims), "template_fallback", outcome.attempts, outcome.rejected)


async def _verify(router: LLMRouter, claims: list[ClaimDraft], pack: EvidencePack,
                  trace: TraceRecorder) -> list[Issue]:
    """Optional second check (live models only): an LLM judges each claim against its evidence.
    Advisory-strict: a 'not supported' verdict rejects the draft; a verifier failure does not approve it."""
    issues: list[Issue] = []
    for idx, claim in enumerate(claims):
        evidence = "\n".join(f"[{e}] {pack.texts.get(e, '')}" for e in claim.evidence_ids)
        request = router.build_request("verify", "verification", {"claim": claim.text, "evidence": evidence},
                                       max_tokens=120)
        try:
            verdict, _ = await router.complete(request, _Verdict.model_validate, trace)
        except AllProvidersFailed:
            issues.append(Issue("VERIFIER_UNAVAILABLE", idx, "verifier unavailable"))
            continue
        if not verdict.supported:
            issues.append(Issue("VERIFIER_REJECTED", idx, verdict.reason[:200]))
    return issues
