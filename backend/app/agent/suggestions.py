"""Suggested follow-up questions shown as chips under an answer.

Rules (from conversational-design guidance: contextual, distinct, few, an easy route to a person):
  - at most MAX_SUGGESTIONS, tied to what this turn was about; never the question just asked;
  - informational by default: every informational suggestion is a question the agent answers (tested by
    sending each one as the next turn: never a refusal);
  - a chip that makes something happen (a ticket) appears ONLY when this answer explicitly offered that action,
    so one click never creates a request the customer was not already offered;
  - after a decline or referral, include a route to a person;
  - nothing after a temporary failure (the UI offers a retry instead).
Suggestions are plain strings composed here, never by the model, and the evaluation scorer reads them as
customer-visible text, so they are covered by the same safety checks as the answer.
"""

from __future__ import annotations

import re
from typing import Literal

from app.agent.composer import GUIDANCE

MAX_SUGGESTIONS = 3

# the questions themselves (each one verified to be answered, not refused)
MIN_DUE = "What is my minimum amount due?"
INTEREST = "What interest applies if I don't pay in full?"
FREE_PERIOD = "How long is my interest-free period?"
LATE_FEE = "What late fee would apply to my balance?"
LOUNGE = "Does my card include lounge access?"
ANNUAL_FEE = "Is my annual fee waived this year?"
FOREX = "What markup applies when I pay in a foreign currency?"
CASH = "What is the fee for a cash withdrawal?"
KYC_HOW = "How do I update my KYC?"
KYC_OK = "Is my KYC up to date?"
LIMIT_WHEN = "When can I apply for a higher limit again?"
DISPUTE_TIME = "How long does a dispute take to resolve?"
REQUEST_TIME = "How long will my request take?"
LOAN = "What are the personal loan terms?"

# informational follow-ups by topic (all answerable from the policy corpus or the account record)
_BY_TOPIC: dict[str, tuple[str, ...]] = {
    "late_payment_fee": (MIN_DUE, INTEREST),
    "minimum_due": (LATE_FEE, INTEREST),
    "revolve_rate": (FREE_PERIOD, MIN_DUE),
    "interest_free_period": (INTEREST, LATE_FEE),
    "annual_fee_waiver": (LOUNGE, LATE_FEE),
    "lounge_access": (ANNUAL_FEE, FOREX),
    "forex_markup": (CASH, LOUNGE),
    "cash_advance_fee": (FOREX, INTEREST),
    "kyc_status": (KYC_HOW, LIMIT_WHEN),
    "limit_review": (LIMIT_WHEN, KYC_OK),
    "decline_reasons": (LIMIT_WHEN, KYC_OK),
    "dispute_process": (DISPUTE_TIME, REQUEST_TIME),
    "service_sla": (REQUEST_TIME, DISPUTE_TIME),
    "duplicate_statement_fee": (LATE_FEE,),
    "personal_loan": (LOAN, LIMIT_WHEN),
    "goodwill_reversal": (REQUEST_TIME, LATE_FEE),
}

# informational follow-ups for a decline, by the approved reason code (POL-GOV-009)
_BY_REASON: dict[str, str] = {"AA04": DISPUTE_TIME, "AA05": LIMIT_WHEN, "AA06": KYC_HOW}

# action chips: only when the answer's guidance explicitly offered that action
_FOR_OFFER: dict[str, str] = {
    GUIDANCE["offer_card_block"]: "Yes, please block my card too",
    GUIDANCE["offer_fee_review"]: "Yes, please ask a staff member to review the fee",
    GUIDANCE["offer_general"]: "Yes, please ask a member of staff to look into this",
    GUIDANCE["offer_limit_request"]: "Yes, please raise a limit change request",
    GUIDANCE["offer_statement"]: "Can I get a copy of my statement?",
}

TALK_TO_PERSON = "I'd like to speak to someone at the bank about this"

STARTERS = (LATE_FEE, ANNUAL_FEE, LIMIT_WHEN)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


Kind = Literal["question", "action", "handoff"]


def suggest(*, message: str, intent: str, topics: list[str], behaviour: str, status: str,
            reason_codes: list[str], guidance: list[str], ticket_queue: str | None) -> list[tuple[str, Kind]]:
    """Up to MAX_SUGGESTIONS (text, kind) pairs. kind: "question" (informational, never raises anything),
    "action" (accepts an action this answer offered; raises a request), "handoff" (asks for a person)."""
    if status in ("temporary_failure", "error"):
        return []
    out: list[tuple[str, Kind]] = []

    def add(text: str, kind: Kind = "question") -> None:
        if all(text != t for t, _ in out) and _norm(text) != _norm(message):
            out.append((text, kind))

    offers = [_FOR_OFFER[g] for g in guidance if g in _FOR_OFFER]
    acted_on = behaviour in ("raise_request", "decline_with_reason")
    if acted_on:  # after a request or a decline, the offered next step is the most useful chip
        for o in offers:
            add(o, "action")

    if behaviour == "raise_request" and ticket_queue:
        add(DISPUTE_TIME if ticket_queue == "DISPUTES" else REQUEST_TIME)
    elif behaviour == "decline_with_reason":
        for code in reason_codes:
            if code in _BY_REASON:
                add(_BY_REASON[code])
        add(TALK_TO_PERSON, "handoff")
    elif behaviour == "refuse" or intent in ("GREETING", "OFF_TOPIC", "UNSUPPORTED"):
        for q in STARTERS:
            add(q)

    for topic in topics:
        for q in _BY_TOPIC.get(topic, ()):
            add(q)
    if intent in ("LIMIT_INFO", "LIMIT_INCREASE_REQUEST"):
        add(LIMIT_WHEN)
    if not acted_on:  # for a plain answer, related questions first; an offered action last
        for o in offers:
            add(o, "action")
    return out[:MAX_SUGGESTIONS]
