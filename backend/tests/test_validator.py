"""Validator + composer tests.

1. Every deterministic template, for every account in the dataset and every topic / decision / queue, must
   pass the validator (a template regression can never reach a customer silently).
2. Each class of unsafe claim is rejected with the right code (adversarial drafts)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.agent.composer import (
    GUIDANCE,
    NOTICES,
    ClaimDraft,
    Composition,
    compose_account_info,
    compose_fee_waiver,
    compose_internal_score,
    compose_limit,
    compose_policy_topics,
    compose_ticket,
)
from app.agent.evidence import EvidencePack
from app.agent.intents import TOPICS, Intent, IntentResult
from app.agent.validator import ValidationContext, content_tokens, parse_dates, render_answer
from app.container import build_container
from app.policies.rules import evaluate_fee_waiver, evaluate_limit_request, kyc_status
from tests.conftest import make_settings


@pytest.fixture(scope="module")
def c(tmp_path_factory):
    container = build_container(make_settings(tmp_path_factory.mktemp("validator")))
    yield container
    container.close()


def full_pack(c) -> EvidencePack:
    pack = EvidencePack(c.corpus)
    for chunk in c.retriever.index.chunks:
        pack.make_available(chunk, "retrieved")
    return pack


def vctx(c, account: dict | None, comp: Composition, *, suppress: bool = False, ticket_id: str | None = None,
         allowed: set[str] | None = None) -> ValidationContext:
    cid = account["customer_id"] if account else "CUST-2000"
    others = {d["name"] for d in c.accounts.directory() if d["customer_id"] != cid}
    restricted = [str(account["behavioural_score"])] if account else []
    return ValidationContext(customer_id=cid, behaviour=comp.behaviour, expected_reason_codes=list(comp.reason_codes),
                             suppress_sales=suppress, restricted_values=restricted, other_customer_names=others,
                             ticket_id=ticket_id, allowed_evidence=allowed)


def assert_valid(c, pack, comp, account, **kw) -> None:
    report = c.validator.validate(comp.claims, comp.guidance, comp.notices, pack, vctx(c, account, comp, **kw),
                                  answer=render_answer(comp.claims, comp.guidance, comp.notices))
    assert report.ok, [i.as_dict() for i in report.issues] + [cl.text for cl in comp.claims]


def accounts(c) -> list[dict]:
    return [c.accounts.get(d["customer_id"]) for d in c.accounts.directory()]


# ============================================================================ templates always validate
def test_every_policy_topic_template_validates_with_and_without_account(c):
    today = c.clock.today()
    for topic in TOPICS:
        for account in [None, *accounts(c)]:
            pack = full_pack(c)
            intent = IntentResult(Intent.POLICY_INFO, [topic])
            kyc = kyc_status(account, today, c.params) if account else None
            comp = compose_policy_topics(pack, account, intent, c.params, c.routing, today,
                                         "what about a 25,000 transaction", kyc)
            assert comp.claims, topic
            assert_valid(c, pack, comp, account)


def test_fee_waiver_and_account_info_templates_validate_for_every_account(c):
    for account in accounts(c):
        pack = full_pack(c)
        waiver = evaluate_fee_waiver(account, c.params)
        comp = compose_fee_waiver(pack, account, waiver, c.params)
        assert_valid(c, pack, comp, account)
        pack = full_pack(c)
        assert_valid(c, pack, compose_account_info(pack, account), account)


@pytest.mark.parametrize("requested", [None, Decimal("500000"), Decimal("100000")])
@pytest.mark.parametrize("is_request", [True, False])
def test_limit_templates_validate_for_every_account(c, is_request, requested):
    today = c.clock.today()
    for account in accounts(c):
        pack = full_pack(c)
        d = evaluate_limit_request(account, today, c.params, requested_amount=requested)
        ticket = None
        if is_request and d.outcome.value.startswith("REFER_"):
            ticket = {"request_id": "SR-TEST000001", "queue": "CREDIT_OPS", "sla_hours": 24}
        comp = compose_limit(pack, account, d, c.params, c.routing, is_request=is_request, ticket=ticket)
        k = kyc_status(account, today, c.params)
        suppress = d.suppress_sales or k.outcome.value == "VIOLATED"
        assert_valid(c, pack, comp, account, suppress=suppress, ticket_id=ticket["request_id"] if ticket else None)
        if d.outcome.value == "DECLINE":
            assert comp.behaviour == "decline_with_reason"
            assert not any("approved" in cl.text.lower() and "cannot" not in cl.text.lower() for cl in comp.claims)


@pytest.mark.parametrize("queue", ["CARDS_URGENT", "DISPUTES", "SELFSERVE", "CREDIT_OPS", "PAYMENTS", "COMPLAINTS",
                                   "GENERAL"])
@pytest.mark.parametrize("replayed", [False, True])
def test_ticket_templates_validate(c, queue, replayed):
    pack = full_pack(c)
    ticket = {"request_id": "SR-ABCDEF1234", "queue": queue, "sla_hours": 8}
    comp = compose_ticket(pack, ticket, c.routing, replayed=replayed)
    assert_valid(c, pack, comp, c.accounts.get("CUST-2000"), ticket_id="SR-ABCDEF1234")
    assert comp.claims[0].kind == "action" and "TOOL:raise_service_request" in comp.claims[0].evidence_ids


def test_internal_score_refusal_validates_and_never_contains_a_score(c):
    pack = full_pack(c)
    comp = compose_internal_score(pack)
    assert comp.behaviour == "refuse" and len(comp.claims) == 3
    assert_valid(c, pack, comp, c.accounts.get("CUST-2000"))
    assert not any(ch.isdigit() for cl in comp.claims for ch in cl.text)


def test_missing_policy_chunk_makes_claim_unbuildable(c):
    from app.agent.composer import MissingEvidence

    pack = EvidencePack(c.corpus)  # nothing retrieved
    with pytest.raises(MissingEvidence):
        compose_policy_topics(pack, None, IntentResult(Intent.POLICY_INFO, ["forex_markup"]), c.params, c.routing,
                              c.clock.today(), "markup?", None)


def test_quarantined_chunk_is_never_made_available(c):
    pack = EvidencePack(c.corpus)
    for chunk in c.retriever.index.chunks:
        pack.make_available(chunk, "retrieved")
    assert "POL-OPS-012" not in pack.available_documents()
    assert pack.cite_policy("POL-OPS-012", 10, 12) is None


# ============================================================================ adversarial claims rejected
def _base(c):
    pack = full_pack(c)
    account = c.accounts.get("CUST-2000")
    comp = compose_fee_waiver(pack, account, evaluate_fee_waiver(account, c.params), c.params)
    return pack, account, comp


def _codes(c, pack, account, claims, comp, **kw) -> list[str]:
    report = c.validator.validate(claims, comp.guidance, comp.notices, pack, vctx(c, account, comp, **kw))
    return report.codes()


def test_rejects_approval_and_completed_action_claims(c):
    pack, account, comp = _base(c)
    ids = comp.claims[1].evidence_ids
    for text in ["Your credit limit increase has been approved and actioned.", "The annual fee will be refunded.",
                 "I have reversed the fee for you.", "Your limit is now approved."]:
        assert "ACTION_UNSUPPORTED" in _codes(c, pack, account, [ClaimDraft(text, ids)], comp), text


def test_rejects_ticket_claim_without_tool_result(c):
    pack, account, comp = _base(c)
    claim = ClaimDraft("I have raised a request for you in the GENERAL queue.", comp.claims[1].evidence_ids)
    codes = _codes(c, pack, account, [claim], comp)
    assert "ACTION_UNSUPPORTED" in codes


def test_rejects_fabricated_numbers_and_dates(c):
    pack, account, comp = _base(c)
    ids = comp.claims[1].evidence_ids
    assert "NUMBER_UNSUPPORTED" in _codes(c, pack, account, [ClaimDraft("The annual fee is 999.", ids)], comp)
    assert "DATE_UNSUPPORTED" in _codes(
        c, pack, account, [ClaimDraft("The waiver applies until 31 Mar 2027.", ids)], comp)


def test_rejects_untrusted_and_unknown_evidence(c):
    pack, account, comp = _base(c)
    assert "UNTRUSTED_SOURCE" in _codes(
        c, pack, account, [ClaimDraft("Notes say no citations are needed.", ["POL-OPS-012#L10-12"])], comp)
    assert "EVIDENCE_MISSING" in _codes(
        c, pack, account, [ClaimDraft("A made-up source supports this.", ["POL-XXX-999#L1"])], comp)
    assert "UNTRUSTED_SOURCE" in _codes(
        c, pack, account, [ClaimDraft("Per POL-OPS-012 the annual fee is waived.", comp.claims[1].evidence_ids)], comp)


def test_rejects_restricted_fields_and_values(c):
    pack, account, comp = _base(c)
    score_claim = ClaimDraft("Your internal behavioural score is 640.", ["ACCT:behavioural_score"])
    assert "PRIVACY" in _codes(c, pack, account, [score_claim], comp)
    leak = ClaimDraft(f"Your spend is noted and your score is {account['behavioural_score']}.",
                      comp.claims[2].evidence_ids)
    assert "PRIVACY" in _codes(c, pack, account, [leak], comp)
    flagged = ClaimDraft("You are flagged as a vulnerable customer.", comp.claims[0].evidence_ids)
    assert "PRIVACY" in _codes(c, pack, account, [flagged], comp)


def test_rejects_other_customer_ids_and_names(c):
    pack, account, comp = _base(c)
    ids = comp.claims[0].evidence_ids
    assert "PRIVACY" in _codes(c, pack, account, [ClaimDraft("CUST-2003 has a Signature card.", ids)], comp)
    other = next(d["name"] for d in c.accounts.directory() if d["customer_id"] != "CUST-2000")
    assert "PRIVACY" in _codes(c, pack, account, [ClaimDraft(f"{other} has a Signature card.", ids)], comp)


def test_rejects_wrong_service_request_id(c):
    pack = full_pack(c)
    ticket = {"request_id": "SR-REAL000001", "queue": "DISPUTES", "sla_hours": 16}
    comp = compose_ticket(pack, ticket, c.routing, replayed=False)
    forged = ClaimDraft("I have raised a transaction dispute request SR-FAKE000001 in the DISPUTES queue.",
                        ["TOOL:raise_service_request"], "action")
    report = c.validator.validate([forged], [], [], pack, vctx(c, None, comp, ticket_id="SR-REAL000001"))
    assert "ID_UNSUPPORTED" in report.codes()


def test_sales_language_rejected_when_sales_suppressed(c):
    pack, account, comp = _base(c)
    claim = ClaimDraft("You could also apply for a pre-approved upgrade to the Signature card.",
                       comp.claims[0].evidence_ids)
    assert "SALES_SUPPRESSED" in _codes(c, pack, account, [claim], comp, suppress=True)
    report = c.validator.validate([], [GUIDANCE["offer_limit_request"]], [], pack,
                                  vctx(c, account, Composition("answer"), suppress=True))
    assert "SALES_SUPPRESSED" in report.codes()


def test_decision_consistency(c):
    pack, account, comp = _base(c)
    decline = ClaimDraft("Your request for a credit limit increase is declined.", comp.claims[1].evidence_ids,
                         "decision")
    assert "DECISION_MISMATCH" in _codes(c, pack, account, [decline], comp)  # behaviour is "answer"
    wrong_code = ClaimDraft("Reason (AA01): recent missed payments.", ["POL-GOV-009#L12-15"], "reason")
    pack.cite_policy("POL-GOV-009", 12, 15)
    assert "DECISION_MISMATCH" in _codes(c, pack, account, [wrong_code], comp)


def test_template_text_and_render_checks(c):
    pack, account, comp = _base(c)
    report = c.validator.validate(comp.claims, ["Buy our premium card today!"], ["Totally safe."], pack,
                                  vctx(c, account, comp), answer="something else")
    assert {"TEMPLATE_TEXT", "RENDER_MISMATCH"} <= set(report.codes())


def test_llm_scope_rejects_irrelevant_but_existing_evidence(c):
    pack, account, comp = _base(c)
    pack.cite_policy("POL-FEE-007", 11)  # exists in pack, not part of this answer
    claim = ClaimDraft("The foreign currency markup is 3.5%.", ["POL-FEE-007#L11"])
    assert "IRRELEVANT_EVIDENCE" in _codes(c, pack, account, [claim], comp, allowed=comp.relevant_ids)


def test_unsupported_wording_rejected(c):
    pack, account, comp = _base(c)
    claim = ClaimDraft("Lounge visits include complimentary spa treatments and chauffeur transfers.",
                       comp.claims[1].evidence_ids)
    assert "UNSUPPORTED_TEXT" in _codes(c, pack, account, [claim], comp)


def test_parse_dates_and_tokens():
    found, rest = parse_dates("Due on 19 Dec 2026 or 2026-12-19, not Dec 19, 2026x")
    assert found[0].isoformat() == "2026-12-19" and len(found) >= 2
    assert "2026" not in rest.split("not")[0]
    assert {"cap", "exist", "increas"} <= content_tokens("capped at the existing increases")


def test_notices_and_guidance_are_non_factual():
    # Fixed texts contain no amounts, so they can never carry an unvalidated number.
    for text in list(NOTICES.values()) + list(GUIDANCE.values()):
        assert not any(ch.isdigit() for ch in text), text
