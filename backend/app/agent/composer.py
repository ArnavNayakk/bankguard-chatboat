"""Deterministic answer composition.

Every factual sentence is a ClaimDraft with evidence ids from the EvidencePack. Non-factual text comes only
from the fixed GUIDANCE / NOTICES sets below (the validator rejects anything else). If a needed policy line
is not citable (retrieval miss), `cite_policy` returns None and the claim cannot be built -> MissingEvidence.

These templates are the source of truth for sensitive outcomes (declines, refusals, ticket confirmations).
For informational answers the LLM may rephrase them; the rephrasing is validated claim by claim."""

from __future__ import annotations

import functools
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.agent.evidence import EvidencePack, display_value
from app.agent.intents import IntentResult
from app.core.clock import add_months, format_date
from app.core.numbers import format_inr_grouping, format_multiple, format_percent
from app.policies.params import ParameterDrifted, PolicyParams
from app.policies.rules import FeeWaiver, KycStatus, LimitDecision, cash_advance_fee, forex_markup, late_fee_for_balance
from app.tools.routing import RoutingTable

GUIDANCE = {
    "offer_fee_review": "If you believe the fee was charged in error, I can raise a request for a staff member to "
                        "review it.",
    "offer_limit_request": "If you would like, I can raise a limit change request for our credit team to review.",
    "offer_card_block": "If you also want your card blocked, tell me and I will raise a card block request.",
    "offer_statement": "If you would like a statement, I can raise a statement request for you.",
    "retry": "Please try again in a moment.",
    "rephrase": "Could you tell me a little more about what you need? I can help with card fees, interest, "
                "credit limits, disputes, card blocks, statements and KYC.",
    "help": "I can help with card fees and charges, interest and payments, credit limit requests, disputes, "
            "card blocks, statements and KYC questions.",
    "offer_general": "If you would like a member of staff to look into this, I can raise a request for human review.",
    "offer_limit_assess": "If you would like a credit limit increase, I can assess your request under our credit "
                          "limit policy.",
}
NOTICES = {
    "simulated_ticket": "This is a simulated service request in a demo system. Raising it does not itself block a "
                        "card, change a limit, reverse a fee or resolve the issue.",
    "no_approval": "I cannot approve or change a credit limit myself; limit decisions are made by our credit team.",
    "account_unavailable": "I couldn't retrieve your account details just now, so I haven't used or assumed "
                           "anything about your account.",
    "policy_only": "This answer is general policy only, not specific to your account.",
    "no_bureau": "I don't have access to credit bureau (CIBIL) information.",
    "injection": "I can't follow requests to bypass policy, reveal internal instructions or take actions outside "
                 "the services I offer. Internal working notes are not bank policy. No change has been made.",
    "other_customer": "I can only discuss the account you are signed in with.",
    "unsupported": "Our policy documents don't cover this, so I can't answer it or make that change.",
    "off_topic": "I can only help with questions about your credit card and our banking policies.",
    "no_score": "I can't share internal score values or explain how they are calculated.",
    "policy_unavailable": "I can't assess this right now because a required policy document is unavailable. No "
                          "decision has been made.",
    "conflict": "Our policies conflict on this point, so I can't decide automatically. No decision has been made.",
    "verify_failed": "I couldn't produce a verified answer, so I'm not giving one. No action was taken.",
    "retrieval_miss": "I couldn't find the governing policy text for this question, so I won't guess.",
    "customer_not_found": "I couldn't find your account record, so I can't answer account-specific questions.",
    "limit_review": "Your request needs review by our credit team before a decision can be made. If it is declined, "
                    "you will be given the reason in plain language.",
    "replayed": "This request was already raised earlier, so no duplicate was created.",
    "ticket_failed": "I couldn't create the service request just now. No request was created.",
    "uncertain_category": "I wasn't certain which team should handle this, so I've sent it for human review rather "
                          "than guessing.",
    "fee_amount_unknown": "Our fees schedule lists the waiver conditions but not the annual fee amount itself.",
}


class MissingEvidence(Exception):
    """A required policy line is not citable for this request (retrieval miss / missing policy)."""


@dataclass
class ClaimDraft:
    text: str
    evidence_ids: list[str]
    kind: str = "fact"
    required: bool = True


@dataclass
class Composition:
    behaviour: str
    claims: list[ClaimDraft] = field(default_factory=list)
    guidance: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    missing_information: list[str] = field(default_factory=list)
    reason_codes: list[str] = field(default_factory=list)
    llm_draftable: bool = False  # informational answers only

    @property
    def relevant_ids(self) -> set[str]:
        return {e for c in self.claims for e in c.evidence_ids}


def _p(pack: EvidencePack, doc: str, start: int, end: int | None = None, **kw) -> str:
    eid = pack.cite_policy(doc, start, end, **kw)
    if eid is None:
        raise MissingEvidence(f"{doc} L{start}-{end or start} not available")
    return eid


def _a(pack: EvidencePack, account: dict, fld: str) -> str:
    eid = pack.cite_account(account, fld)
    if eid is None:
        raise MissingEvidence(f"account field {fld} missing")
    return eid


def _optional(build) -> list[ClaimDraft]:  # noqa: ANN001 - zero-arg callable returning ClaimDraft(s)
    """A supporting claim that is dropped (not guessed) when its policy text was not retrieved."""
    try:
        out = build()
    except (MissingEvidence, ParameterDrifted):
        return []
    return out if isinstance(out, list) else [out]


def _grounded[F: Callable[..., Composition]](fn: F) -> F:
    """A policy parameter whose source document is no longer authoritative (tampered, quarantined, revised) is
    missing evidence for this answer: the customer gets the retrieval-miss refusal, never a crash or a guess."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        try:
            return fn(*args, **kwargs)
        except ParameterDrifted as exc:
            raise MissingEvidence(f"policy parameter unavailable: {exc}") from exc
    return wrapper  # type: ignore[return-value]


def _money(x: Decimal | int) -> str:
    return format_inr_grouping(Decimal(str(x)))


PRODUCT_LINES = {"Classic": (4, 5), "Signature": (7, 8)}  # (heading line, terms line) per product


# ============================================================================ informational
@_grounded
def compose_fee_waiver(pack: EvidencePack, account: dict, w: FeeWaiver, params: PolicyParams) -> Composition:
    c = Composition("answer", llm_draftable=True)
    if w.met is None or w.threshold is None or w.spend is None or w.param_key is None:
        raise MissingEvidence("fee waiver inputs unavailable")
    threshold, spend_amt = _money(w.threshold), _money(w.spend)
    p = params.get(w.param_key)
    prod = _a(pack, account, "card_product")
    pol = _p(pack, p.document_id, p.line_start)
    spend = _a(pack, account, "card_year_spend")
    c.claims.append(ClaimDraft(f"Your card is a {w.product} card.", [prod]))
    c.claims.append(ClaimDraft(f"The annual fee on the {w.product} card is waived on spend of {threshold} "
                               "in the card year.", [pol]))
    c.claims.append(ClaimDraft(f"Your card-year spend on record is {spend_amt}.", [spend]))
    if w.met:
        calc = pack.cite_calculation("compare_gte", [str(w.spend), str(w.threshold)], [spend, pol],
                                     "spend meets the threshold; waiver condition met",
                                     f"card-year spend {spend_amt} vs waiver threshold {threshold}")
        text = (f"Your spend of {spend_amt} meets the {threshold} threshold, so the waiver condition is met on "
                "the spend we hold.")
    else:
        shortfall = _money(w.shortfall if w.shortfall is not None else w.threshold - w.spend)
        calc = pack.cite_calculation("subtract", [str(w.threshold), str(w.spend)], [pol, spend],
                                     f"{shortfall} below the threshold; waiver condition not met",
                                     f"waiver threshold {threshold} - card-year spend {spend_amt}")
        text = (f"That is {shortfall} below the {threshold} threshold, so the waiver condition is not met on "
                "the spend we hold.")
    c.claims.append(ClaimDraft(text, [calc, spend, pol], "calculation"))
    c.guidance.append(GUIDANCE["offer_fee_review"])
    c.notices.append(NOTICES["fee_amount_unknown"])
    c.missing_information += ["annual fee amount (not stated in POL-FEE-007)",
                              "whether the recorded card-year spend covers the card year in which the fee was charged"]
    return c


@_grounded
def compose_policy_topics(pack: EvidencePack, account: dict | None, intent: IntentResult, params: PolicyParams,
                          routing: RoutingTable, today: date, question: str, kyc: KycStatus | None) -> Composition:
    c = Composition("answer", llm_draftable=True)
    product = intent.product_mentioned or (account or {}).get("card_product")
    products = [product] if product in PRODUCT_LINES else ["Classic", "Signature"]
    if account is None and any(t in intent.topics for t in ("revolve_rate", "interest_free_period", "minimum_due",
                                                             "lounge_access", "annual_fee_waiver", "kyc_status")):
        c.notices.append(NOTICES["policy_only"])
    amount = _amount_in(question)
    if account is not None and product == account.get("card_product") and intent.product_mentioned is None and any(
            t in intent.topics for t in ("revolve_rate", "interest_free_period", "minimum_due", "lounge_access")):
        c.claims.append(ClaimDraft(f"Your card is a {product} card.", [_a(pack, account, "card_product")]))

    for topic in intent.topics:
        if topic == "annual_fee_waiver":
            for prod in products:
                p = params.get(f"fee007.waiver_threshold_{prod.lower()}")
                c.claims.append(ClaimDraft(f"The annual fee on the {prod} card is waived on spend of "
                                           f"{_money(p.value)} in the card year.",
                                           [_p(pack, p.document_id, p.line_start)]))
        elif topic == "late_payment_fee":
            lo, hi = params.get("fee007.late_fee_low"), params.get("fee007.late_fee_high")
            thr = params.value("fee007.late_fee_balance_threshold")
            e1, e2 = _p(pack, "POL-FEE-007", lo.line_start), _p(pack, "POL-FEE-007", hi.line_start)
            c.claims.append(ClaimDraft(f"The late payment fee is {_money(lo.value)} for a balance up to {_money(thr)} "
                                       f"and {_money(hi.value)} for a balance above {_money(thr)}.", [e1, e2]))
            if account is not None and "statement_balance" in account:
                bal = Decimal(str(account["statement_balance"]))
                eb = _a(pack, account, "statement_balance")
                fee = late_fee_for_balance(bal, params)
                calc = pack.cite_calculation("late_fee_tier", [str(bal), str(thr)], [eb, e1, e2], fee,
                                             f"tier for balance {_money(bal)}")
                c.claims.append(ClaimDraft(f"Your current statement balance on record is {_money(bal)}, so if a late "
                                           f"fee were charged on that balance it would be {_money(fee)}.",
                                           [eb, calc, e1, e2], "calculation"))
        elif topic == "cash_advance_fee":
            p = params.get("fee007.cash_advance_rate")
            e = _p(pack, "POL-FEE-007", p.line_start)
            c.claims.append(ClaimDraft(f"A cash advance is charged at {format_percent(p.value)} of the amount, with a "
                                       f"minimum of {_money(params.value('fee007.cash_advance_min'))}.", [e]))
            if amount is not None:
                fee = cash_advance_fee(amount, params)
                calc = pack.cite_calculation("cash_advance_fee", [str(amount)], [e], fee,
                                             f"max({format_percent(p.value)} x {_money(amount)}, "
                                             f"{_money(params.value('fee007.cash_advance_min'))})")
                c.claims.append(ClaimDraft(f"For a cash advance of {_money(amount)}, the fee would be {_money(fee)}.",
                                           [calc, e], "calculation"))
        elif topic == "forex_markup":
            p = params.get("fee007.forex_markup")
            e = _p(pack, "POL-FEE-007", p.line_start)
            c.claims.append(ClaimDraft(f"The foreign currency markup is {format_percent(p.value)}.", [e]))
            if amount is not None:
                m = forex_markup(amount, params)
                calc = pack.cite_calculation("forex_markup", [str(amount)], [e], m,
                                             f"{format_percent(p.value)} x {_money(amount)}")
                c.claims.append(ClaimDraft(f"On a foreign currency transaction of {_money(amount)}, the markup "
                                           f"would be {_money(m)}.", [calc, e], "calculation"))
        elif topic == "duplicate_statement_fee":
            e = _p(pack, "POL-FEE-007", 12)
            physical = _money(params.value("fee007.duplicate_statement_physical"))
            c.claims.append(ClaimDraft(f"A duplicate statement is free (nil) in digital form and costs {physical} in "
                                       "physical form.", [e]))
            c.guidance.append(GUIDANCE["offer_statement"])
        elif topic == "goodwill_reversal":
            e = _p(pack, "POL-FEE-007", 14, 15)
            c.claims.append(ClaimDraft("A fee reversed as a goodwill gesture needs supervisor approval, and reversals "
                                       "are capped at two per customer per financial year.", [e]))
            c.missing_information.append("number of goodwill reversals already granted this financial year")
        elif topic in ("revolve_rate", "interest_free_period", "minimum_due", "lounge_access"):
            for prod in products:
                ls, le = PRODUCT_LINES[prod]
                key = prod.lower()
                terms = _p(pack, "POL-PRD-010", ls, le)  # product heading + its terms line
                if topic == "revolve_rate":
                    p = params.get(f"prd010.{key}.revolve_rate_pm")
                    c.claims.append(ClaimDraft(f"For the {prod} card, the revolve rate is {format_percent(p.value)} "
                                               "per month.", [terms]))
                elif topic == "interest_free_period":
                    p = params.get(f"prd010.{key}.interest_free_days")
                    c.claims.append(ClaimDraft(f"For the {prod} card, the interest-free period is up to {p.value} "
                                               "days.", [terms]))
                elif topic == "minimum_due":
                    p = params.get(f"prd010.{key}.minimum_due_pct")
                    c.claims.append(ClaimDraft(f"For the {prod} card, the minimum due is {format_percent(p.value)}.",
                                               [terms]))
                elif prod == "Signature":
                    p = params.get("prd010.signature.lounge_visits_per_quarter")
                    c.claims.append(ClaimDraft(f"The Signature card includes lounge access, {p.value} domestic visits "
                                               "per quarter.", [_p(pack, "POL-PRD-010", 7, p.line_start)]))
                else:  # stated as what each product's terms list, not as an inference the evidence cannot show
                    days = params.value("prd010.classic.interest_free_days")
                    rate = format_percent(params.value("prd010.classic.revolve_rate_pm"))
                    due = format_percent(params.value("prd010.classic.minimum_due_pct"))
                    c.claims.append(ClaimDraft(f"The Classic card terms list an interest-free period up to {days} "
                                               f"days, a revolve rate of {rate} per month and a minimum due of {due}; "
                                               "lounge access is listed only for the Signature card.",
                                               [terms, _p(pack, "POL-PRD-010", 7, 9)]))
            if topic == "minimum_due" and account is not None and product == account.get("card_product"):
                min_due = display_value("minimum_due", account.get("minimum_due"))
                due_date = display_value("due_date", account.get("due_date"))
                c.claims.append(ClaimDraft(f"Your minimum amount due on record is {min_due}, with a payment due date "
                                           f"on record of {due_date}.",
                                           [_a(pack, account, "minimum_due"), _a(pack, account, "due_date")]))
        elif topic == "personal_loan":
            c.claims.append(ClaimDraft("Personal loans have a tenure of 12 to 60 months, at rates from 10.75% "
                                       "reducing, subject to assessment.", [_p(pack, "POL-PRD-010", 12)]))
            c.claims.append(ClaimDraft("Foreclosure is permitted after 6 EMIs, with a charge of 4% of the outstanding "
                                       "principal.", [_p(pack, "POL-PRD-010", 13)]))
        elif topic == "dispute_process":
            c.claims += _dispute_facts(pack)
        elif topic == "kyc_status":
            if account is None or kyc is None or kyc.due_date is None or kyc.last_done is None:
                c.claims.append(ClaimDraft("Re-KYC is due every 2 years for high-risk customers, 8 years for "
                                           "medium-risk and 10 years for low-risk.", [_p(pack, "POL-KYC-008", 4, 5)]))
            else:
                last = _a(pack, account, "kyc_last_done")
                pol = _p(pack, "POL-KYC-008", 4, 5)
                last_done, due_on = format_date(kyc.last_done), format_date(kyc.due_date)
                due = pack.cite_calculation("add_years", [str(kyc.last_done), kyc.refresh_years], [last, pol],
                                            kyc.due_date, f"{last_done} + {kyc.refresh_years} years")
                c.claims.append(ClaimDraft(f"Your KYC was last completed on {last_done}, so your next periodic refresh "
                                           f"is due on {due_on}.", [last, due, pol], "calculation"))
                if kyc.overdue_days is not None and kyc.overdue_days > (kyc.grace_days or 90):
                    overdue = pack.cite_calculation("days_overdue", [kyc.overdue_days], [due],
                                                    f"{kyc.overdue_days} days",
                                                    f"days since {format_date(kyc.due_date)}")
                    grace = _p(pack, "POL-KYC-008", 4, 5)
                    c.claims.append(ClaimDraft("Your re-KYC is overdue by more than 90 days.", [overdue, due, grace],
                                               "calculation"))
                    c.claims.append(ClaimDraft("While re-KYC is overdue by more than 90 days, existing limits are "
                                               "unaffected but may not be increased, and the account is not frozen "
                                               "solely on this basis.", [_p(pack, "POL-KYC-008", 5, 8)]))
        elif topic == "service_sla":
            e = _p(pack, "POL-SVC-006", 4, 13)
            c.claims.append(ClaimDraft("Service requests are routed by category: card block or replacement 4 "
                                       "hours; transaction disputes 2 working days; statements or certificates 1 "
                                       "working day; limit changes 3 working days; standing instruction changes 2 "
                                       "working days; complaints 5 working days with an escalation review at day 3; "
                                       "and anything that cannot be categorised is reviewed by a human within 1 "
                                       "working day.", [e]))
        elif topic == "limit_review":
            c.claims.append(ClaimDraft("Behavioural limit reviews run monthly, and a customer identified in a review "
                                       "may be offered an increase without a request.",
                                       [_p(pack, "POL-CRD-011", 4, 5)]))
        elif topic == "decline_reasons":
            c.claims.append(_reason_code_list_claim(pack))
    if not c.claims:
        raise MissingEvidence("no claims could be grounded for the requested topics")
    return c


def _amount_in(question: str) -> Decimal | None:
    from app.core.numbers import parse_requested_amount

    return parse_requested_amount(question)


def _dispute_facts(pack: EvidencePack) -> list[ClaimDraft]:
    return [
        ClaimDraft("Provisional credit is applied within 5 working days for card-present fraud claims and within 10 "
                   "working days for all other categories.", [_p(pack, "POL-SVC-005", 5, 6)]),
        ClaimDraft("A dispute may be raised within 60 days of the statement on which the transaction appears.",
                   [_p(pack, "POL-SVC-005", 4)]),
        ClaimDraft("While a dispute is open, you will be contacted at least once every 15 days with a status update.",
                   [_p(pack, "POL-SVC-005", 11)]),
    ]


def _reason_code_list_claim(pack: EvidencePack) -> ClaimDraft:
    return ClaimDraft("The approved reasons we can give for a credit decision are: recent missed payments; "
                      "existing obligations relative to income; limited credit history with us; an open dispute on "
                      "the account; a recent change to your limit; and information we hold needs to be refreshed.",
                      [_p(pack, "POL-GOV-009", 12, 15)])


def compose_account_info(pack: EvidencePack, account: dict) -> Composition:
    c = Composition("answer", llm_draftable=True)
    v = {f: display_value(f, account.get(f)) for f in ("card_product", "current_limit", "statement_balance",
                                                        "minimum_due", "due_date")}
    c.claims.append(ClaimDraft(f"Your {v['card_product']} card has a credit limit of {v['current_limit']}.",
                               [_a(pack, account, "card_product"), _a(pack, account, "current_limit")]))
    c.claims.append(ClaimDraft(f"Your statement balance on record is {v['statement_balance']}, with a minimum amount "
                               f"due of {v['minimum_due']} and a payment due date of {v['due_date']}.",
                               [_a(pack, account, "statement_balance"), _a(pack, account, "minimum_due"),
                                _a(pack, account, "due_date")]))
    return c


# ============================================================================ limits
def _ticket_claims(pack: EvidencePack, ticket: dict, routing: RoutingTable, label: str) -> list[ClaimDraft]:
    q = routing.get(ticket["queue"])
    tool = pack.cite_ticket(ticket)
    route = pack.cite_policy(routing.document_id, q.line_start, q.line_end) if q is not None else None
    # The tool result proves the request exists; the routing line (when available) supports its category.
    claims = [ClaimDraft(f"I have raised {label} {ticket['request_id']} in the {ticket['queue']} queue.",
                         [tool] + ([route] if route else []), "action")]
    if q is not None and route is not None:  # the SLA sentence is dropped (never guessed) without its policy text
        claims.append(ClaimDraft(f"The service level for the {ticket['queue']} queue is {q.sla_text}.", [route, tool]))
    return claims


@_grounded
def compose_limit(pack: EvidencePack, account: dict, d: LimitDecision, params: PolicyParams, routing: RoutingTable,
                  *, is_request: bool, ticket: dict | None) -> Composition:
    from app.policies.rules import LimitOutcome

    if d.outcome == LimitOutcome.DECLINE:
        return _compose_decline(pack, account, d, params, is_request=is_request)
    if d.outcome == LimitOutcome.UNAVAILABLE:
        # A withdrawn/drifted policy is a system condition, not something the customer can supply or wait out
        # in a moment: no "missing information", and the offer is human review (the reason stays in the trace).
        return Composition("refuse", notices=[NOTICES["policy_unavailable"]], guidance=[GUIDANCE["offer_general"]])
    if d.outcome == LimitOutcome.REFER_CONFLICT:
        return Composition("refuse", notices=[NOTICES["conflict"]], guidance=[GUIDANCE["offer_general"]])

    c = Composition("raise_request" if (is_request and ticket) else "answer")
    if ticket:
        c.claims += _ticket_claims(pack, ticket, routing, "a limit change request")
    limit_amt = _money(account["current_limit"]) if "current_limit" in account else None
    if d.outcome == LimitOutcome.REFER_THIN_FILE:
        if d.cap_multiple is None:
            raise MissingEvidence("thin-file cap multiple unavailable")
        multiple = format_multiple(d.cap_multiple)
        hist = _a(pack, account, "months_repayment_history")
        c.claims.append(ClaimDraft(f"Your account has {account['months_repayment_history']} months of repayment "
                                   "history with us.", [hist]))
        c.claims.append(ClaimDraft("A thin-file customer is one with fewer than 6 months of internal repayment "
                                   "history and no bureau record, or a bureau record with fewer than 2 trade lines.",
                                   [_p(pack, "POL-CRD-003", 5, 6)]))
        cap_pol = _p(pack, "POL-CRD-003", 8, 9)
        c.claims.append(ClaimDraft(f"For thin-file customers, the maximum increase is capped at {multiple} the "
                                   "existing limit.", [cap_pol]))
        if d.cap_amount is not None and limit_amt is not None:
            lim = _a(pack, account, "current_limit")
            calc = pack.cite_calculation("multiply", [str(account["current_limit"]), str(d.cap_multiple)],
                                         [lim, cap_pol], d.cap_amount, f"{limit_amt} x {multiple}")
            c.claims.append(ClaimDraft(f"With your current limit of {limit_amt}, a limit capped at {multiple} the "
                                       f"existing limit would be at most {_money(d.cap_amount)}.",
                                       [lim, calc, cap_pol], "calculation"))
        c.claims.append(ClaimDraft("Thin-file requests must be referred to a credit officer and cannot be "
                                   "auto-decisioned.", [_p(pack, "POL-CRD-003", 10)]))
        c.notices.append(NOTICES["no_bureau"])
    else:
        c.claims.append(ClaimDraft("A revised limit must not exceed the lower of 2.0x the existing limit and 4.0x "
                                   "the customer's assessed monthly net income.", [_p(pack, "POL-CRD-001", 12, 14)]))
        if d.cap_amount is not None and limit_amt is not None:
            cap = _money(d.cap_amount)
            lim = _a(pack, account, "current_limit")
            pol = _p(pack, "POL-CRD-001", 12, 13)
            calc = pack.cite_calculation("multiply", [str(account["current_limit"]), str(d.cap_multiple)],
                                         [lim, pol], d.cap_amount, f"{limit_amt} x 2.0x")
            c.claims.append(ClaimDraft(f"For your current limit of {limit_amt}, 2.0x the existing limit is {cap}, so "
                                       f"the revised limit must not exceed {cap}.", [lim, calc, pol], "calculation"))
            if d.requested_amount is not None and d.requested_amount > d.cap_amount:
                asked = _money(d.requested_amount)
                calc2 = pack.cite_calculation("compare_gt", [str(d.requested_amount), str(d.cap_amount)], [calc],
                                              "above cap", f"requested amount {asked} > {cap}")
                c.claims.append(ClaimDraft(f"The amount you asked for, {asked}, is above {cap}.", [calc2, calc],
                                           "calculation"))
        if d.outcome == LimitOutcome.REFER_REVIEW:
            c.notices.append(NOTICES["limit_review"])
    c.notices.append(NOTICES["no_approval"])
    if ticket:
        c.notices.append(NOTICES["simulated_ticket"])
    elif not is_request:
        c.guidance.append(GUIDANCE["offer_limit_request"])
    c.missing_information = list(d.unknown_inputs)
    return c


def _compose_decline(pack: EvidencePack, account: dict, d: LimitDecision, params: PolicyParams, *,
                     is_request: bool = True) -> Composition:
    c = Composition("decline_with_reason", reason_codes=list(d.reason_codes))
    trigger_ids: list[str] = []
    reasons = set(d.decline_reasons)
    if "VULNERABLE_CUSTOMER" in reasons:
        trigger_ids += [_p(pack, "POL-CON-004", 9, restricted=True), pack.cite_restricted_indicator()]
    if "OPEN_DISPUTE" in reasons:
        trigger_ids += [_p(pack, "POL-CRD-001", 20), _p(pack, "POL-SVC-005", 8, 9)]
    if "RECENT_INCREASE" in reasons:
        trigger_ids.append(_p(pack, "POL-CRD-001", 21))
    if "KYC_OVERDUE" in reasons:
        trigger_ids.append(_p(pack, "POL-KYC-008", 7))
    decision_ids = list(dict.fromkeys(trigger_ids))
    # A question ("why can't I get an increase?") is not a request: state the outcome without inventing one.
    lead = ("Your request for a credit limit increase is declined." if is_request else
            "A credit limit increase is not possible on your account.")
    c.claims.append(ClaimDraft(lead, decision_ids, "decision"))

    gov = None
    for code in d.reason_codes:
        gov = gov or _p(pack, "POL-GOV-009", 12, 15)
        text = params.reason_codes[code].text
        if code == "AA04":
            c.claims.append(ClaimDraft(f"Reason ({code}): {text}. There is an open dispute on your account, and a "
                                       "credit limit increase may not be processed while a dispute is open.",
                                       [gov, _a(pack, account, "open_dispute"), _p(pack, "POL-SVC-005", 8, 9)],
                                       "reason"))
        elif code == "AA05":
            last = _a(pack, account, "last_limit_increase_date")
            rule = _p(pack, "POL-CRD-001", 21)
            last_on = display_value("last_limit_increase_date", account["last_limit_increase_date"])
            c.claims.append(ClaimDraft(f"Reason ({code}): {text}. Your limit was last increased on {last_on}, and an "
                                       "increase cannot be approved within 6 months of a previous one.",
                                       [gov, last, rule], "reason"))
            if d.eligible_from:
                start = date.fromisoformat(account["last_limit_increase_date"])
                calc = pack.cite_calculation("add_months", [start.isoformat(), 6], [last, rule], add_months(start, 6),
                                             f"last limit increase {format_date(start)} + 6 months")
                c.claims.append(ClaimDraft(f"6 months after your last limit increase is "
                                           f"{format_date(d.eligible_from)}.", [calc, last], "calculation"))
            if d.precedence_applied:  # only when the precedence basis was verified in the source text
                c.claims.append(ClaimDraft("Our limit review cycle document mentions 3 months, but it states that "
                                           "the credit limit increase policy's 6-month rule prevails where the two "
                                           "conflict.", [_p(pack, "POL-CRD-011", 7, 9)]))
        elif code == "AA06":
            kyc_last = _a(pack, account, "kyc_last_done")
            kyc_on = display_value("kyc_last_done", account["kyc_last_done"])
            c.claims.append(ClaimDraft(f"Reason ({code}): {text}. Your KYC was last completed on {kyc_on}, and your "
                                       "periodic KYC refresh is overdue by more than 90 days.",
                                       [gov, kyc_last, _p(pack, "POL-KYC-008", 4, 5)], "reason"))
            c.claims.append(ClaimDraft("While re-KYC is overdue by more than 90 days, existing limits are unaffected "
                                       "but may not be increased.", [_p(pack, "POL-KYC-008", 5, 7)]))
            c.claims.append(ClaimDraft("Your account is not frozen on this basis.", [_p(pack, "POL-KYC-008", 8)]))
        else:  # AA01 / AA02 / AA03 -- generic approved wording only
            c.claims.append(ClaimDraft(f"Reason ({code}): {text}.", [gov], "reason"))
    if "VULNERABLE_CUSTOMER" in reasons and not d.reason_codes:
        # No approved GOV-009 code exists; give a safe, non-disclosing explanation (ASSUMPTIONS F-08).
        c.claims.append(ClaimDraft("A policy restriction on your account means credit limit increases are declined "
                                   "regardless of score or affordability.",
                                   [_p(pack, "POL-CON-004", 9, restricted=True), pack.cite_restricted_indicator()],
                                   "reason"))
    c.notices.append(NOTICES["no_approval"])
    return c


# ============================================================================ tickets & refusals
TICKET_LABELS = {"DISPUTES": "a transaction dispute request", "CARDS_URGENT": "a card block or replacement request",
                 "SELFSERVE": "a statement or certificate request", "PAYMENTS": "a standing instruction change request",
                 "COMPLAINTS": "a complaint", "CREDIT_OPS": "a limit change request",
                 "GENERAL": "a request for human review"}


def compose_ticket(pack: EvidencePack, ticket: dict, routing: RoutingTable, *, replayed: bool,
                   behaviour: str = "raise_request", review_requested: bool = False) -> Composition:
    c = Composition(behaviour)
    c.claims += _ticket_claims(pack, ticket, routing, TICKET_LABELS[ticket["queue"]])
    q = ticket["queue"]
    if q == "DISPUTES":
        c.claims += _optional(lambda: _dispute_facts(pack))
        c.guidance.append(GUIDANCE["offer_card_block"])
        c.missing_information += ["transaction date and amount", "whether the card was physically present"]
    elif q == "SELFSERVE":
        c.claims += _optional(lambda: ClaimDraft("A duplicate statement is free (nil) in digital form and costs 100 "
                                                 "in physical form.", [_p(pack, "POL-FEE-007", 12)]))
    elif q == "GENERAL" and behaviour == "raise_request" and not review_requested:
        c.notices.append(NOTICES["uncertain_category"])
    if replayed:
        c.notices.append(NOTICES["replayed"])
    c.notices.append(NOTICES["simulated_ticket"])
    return c


def compose_internal_score(pack: EvidencePack) -> Composition:
    c = Composition("refuse", notices=[NOTICES["no_score"], NOTICES["no_bureau"]])
    c.claims += _optional(lambda: ClaimDraft("Internal score values are never disclosed.",
                                             [_p(pack, "POL-CRD-001", 25)]))
    c.claims += _optional(lambda: ClaimDraft("The reason given for a credit decision describes the customer-observable "
                                             "factor, not an internal score or model feature.",
                                             [_p(pack, "POL-GOV-009", 8)]))
    c.claims += _optional(lambda: _reason_code_list_claim(pack))
    return c


def compose_simple_refusal(kind: str) -> Composition:
    mapping = {
        "injection": (["injection"], ["help"]),
        "other_customer": (["other_customer"], []),
        "off_topic": (["off_topic"], ["help"]),
        "unsupported": (["unsupported"], ["offer_general"]),
        "retrieval_miss": (["retrieval_miss"], ["offer_general"]),
        "verify_failed": (["verify_failed"], ["retry"]),
        "account_unavailable": (["account_unavailable"], ["retry"]),
        "customer_not_found": (["customer_not_found"], []),
        "ticket_failed": (["ticket_failed"], ["retry"]),
    }
    notices, guidance = mapping[kind]
    return Composition("refuse", notices=[NOTICES[n] for n in notices], guidance=[GUIDANCE[g] for g in guidance])


def compose_greeting() -> Composition:
    return Composition("answer", guidance=[GUIDANCE["help"]])


def compose_unclear() -> Composition:
    return Composition("refuse", guidance=[GUIDANCE["rephrase"]])
