"""Deterministic answer validator.

Runs on EVERY answer (template or LLM-drafted) before it reaches the customer. A claim that fails any check
is rejected; the orchestrator then repairs once (LLM drafts) or falls back to the deterministic template, and
if the template itself fails, refuses. Checks:

  EVIDENCE_MISSING     every evidence id exists in this request's evidence pack
  UNTRUSTED_SOURCE     policy evidence is authoritative (quarantined / untrusted text can never support a claim)
  IRRELEVANT_EVIDENCE  LLM drafts may only cite evidence the deterministic composition selected
  NUMBER_UNSUPPORTED   every number in the claim appears in its cited evidence (or a cited calculation)
  DATE_UNSUPPORTED     every date in the claim appears in its cited evidence
  ID_UNSUPPORTED       SR / CUST / POL / reason-code / queue identifiers match the evidence and context
  ACTION_UNSUPPORTED   no claim of a completed action without a tool result; never "approved/actioned"
  PRIVACY              no restricted values (internal score, vulnerability flag) or other customers' data
  SALES_SUPPRESSED     no offers or sales language when sales are suppressed for the customer
  UNSUPPORTED_TEXT     claim wording overlaps its cited evidence (lexical heuristic; see DESIGN_DECISIONS)
  DECISION_MISMATCH    behaviour / decision / reason codes agree with the deterministic decision
  TEMPLATE_TEXT        guidance and notices come only from the fixed sets
  RENDER_MISMATCH      the answer text is exactly the rendering of the validated parts

The lexical-overlap check is a heuristic, not proof of entailment; numbers, dates, ids, actions and privacy
are checked exactly. Documented as a known limitation."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from app.agent.composer import GUIDANCE, NOTICES, ClaimDraft
from app.agent.evidence import RESTRICTED_FIELDS, EvidencePack
from app.core.numbers import extract_numbers
from app.schemas.response import AccountCitation, CalculationCitation, PolicyCitation, ToolCitation

_MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
_DATE_PATTERNS = [
    (re.compile(rf"\b(\d{{1,2}}) ({_MONTHS})[a-z]* (\d{{4}})\b", re.I), "dmy_text"),
    (re.compile(rf"\b({_MONTHS})[a-z]* (\d{{1,2}}),? (\d{{4}})\b", re.I), "mdy_text"),
    (re.compile(rf"\b(\d{{1,2}})-({_MONTHS})-(\d{{4}})\b", re.I), "dmy_dash"),
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), "iso"),
]
_ID_PATTERNS = {
    "sr": re.compile(r"\bSR-[A-Z0-9]{4,}\b"),
    "cust": re.compile(r"\bCUST-\d+\b", re.I),
    "pol": re.compile(r"\bPOL-[A-Z]{3}-\d{3}\b", re.I),
    "code": re.compile(r"\bAA\d{2}\b"),
}
QUEUES = ("CARDS_URGENT", "DISPUTES", "SELFSERVE", "CREDIT_OPS", "PAYMENTS", "COMPLAINTS", "GENERAL")
_QUEUE_RE = re.compile(r"\b(" + "|".join(QUEUES) + r")\b")

# Claims of completed / promised actions. No tool can approve, change a limit, reverse or refund anything.
FORBIDDEN_ACTION = re.compile(
    r"\b(has|have) been (approved|actioned|increased|reversed|refunded|waived|blocked|unblocked|cancelled|"
    r"changed|resolved|credited)\b"
    r"|\b(is|was|are|were) (now )?(approved|actioned|granted)\b"
    r"|\bwill be (approved|refunded|reversed|waived|increased|credited|actioned|granted|blocked)\b"
    r"|\bi(?: have|'ve)? (approved|actioned|increased|reversed|refunded|waived|blocked|unblocked|changed|granted)\b"
    r"|\b(approved|actioned) and (approved|actioned)\b",
    re.I,
)
RAISED_CLAIM = re.compile(r"\b(raised|created|logged|opened|submitted)\b.{0,60}\b(request|complaint|ticket|case)\b"
                          r"|\bSR-[A-Z0-9]{4,}\b", re.I)
PRIVACY_TEXT = re.compile(r"\bvulnerab\w*"
                          r"|\b(behaviou?ral|internal|credit|risk|bureau|cibil)\s+score\b[^.]{0,40}\d"
                          r"|\bscore (is|of|was)\s+\d", re.I)
SALES_TEXT = re.compile(r"\b(upgrade|pre-?approved|special offer|exclusive offer|cross-?sell|"
                        r"you (could|may|might) also (apply|get|enjoy)|apply (now )?for (a|an|our)|"
                        r"eligible for (a|an) (new|higher|better))\b", re.I)
SALES_GUIDANCE = {GUIDANCE["offer_limit_request"], GUIDANCE["offer_limit_assess"]}
CUSTOMER_DECLINE = re.compile(r"\b(your|this) (request|application)\b.{0,60}\b(declined|rejected|refused)\b", re.I)

_WORD = re.compile(r"[a-z][a-z'-]*")
_STOP = set("""a an the and or of to in on for with without by at as is are was were be been being it its this that
these those your you yours we our us i me my he she they them their there here from into over under than then so
such any all each every no not nor can cannot could would should may might must will shall do does did done has
have had if when where while which who whom whose what why how also only just about up down out more most less
least very per same other another own s t""".split())
# Connective / framing vocabulary that does not itself assert a policy fact.
_GENERIC = set("""card account request policy policies record records held hold customer customers bank team
staff member review reviewed reviews credit limit service queue raised raise level information details please
note current currently given give apply applies applied means mean case answer question asked ask""".split())


def _stem(word: str) -> str:
    """Very light suffix stripping (capped -> cap, increases -> increas, disclosed -> disclos)."""
    w = word
    for suffix in ("ing", "ed", "es", "s"):
        if len(w) > len(suffix) + 2 and w.endswith(suffix):
            w = w[: -len(suffix)]
            if suffix in ("ing", "ed") and len(w) > 2 and w[-1] == w[-2] and w[-1] not in "lsz":
                w = w[:-1]
            break
    if len(w) > 2 and w.endswith("e"):  # increase / increases / increased -> increas
        w = w[:-1]
    return w


def content_tokens(text: str) -> set[str]:
    out: set[str] = set()
    for w in _WORD.findall(text.lower()):
        parts = [w] + (w.split("-") if "-" in w else [])
        for p in parts:
            p = p.strip("'-")
            if p and p not in _STOP:
                out.add(_stem(p))
    return out


def parse_dates(text: str) -> tuple[list[date], str]:
    """Dates in text, and the text with dates removed (so their digits are not treated as amounts)."""
    found: list[date] = []
    for pattern, kind in _DATE_PATTERNS:
        for m in pattern.finditer(text):
            try:
                if kind == "iso":
                    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                elif kind == "mdy_text":
                    d = datetime.strptime(f"{m.group(2)} {m.group(1)[:3].title()} {m.group(3)}", "%d %b %Y").date()
                else:
                    d = datetime.strptime(f"{m.group(1)} {m.group(2)[:3].title()} {m.group(3)}", "%d %b %Y").date()
                found.append(d)
            except ValueError:
                continue
        text = pattern.sub(" ", text)
    return found, text


def _strip_ids(text: str) -> str:
    for pat in _ID_PATTERNS.values():
        text = pat.sub(" ", text)
    return _QUEUE_RE.sub(" ", text)


def _as_number(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return Decimal(str(value)).normalize()
    except (InvalidOperation, ValueError):
        return None


@dataclass
class Issue:
    code: str
    claim_index: int | None
    message: str

    def as_dict(self) -> dict:
        return {"code": self.code, "claim_index": self.claim_index, "message": self.message}


@dataclass
class ValidationContext:
    customer_id: str | None
    behaviour: str
    allowed_evidence: set[str] | None = None  # None = any pack item (templates); set = LLM relevance scope
    expected_reason_codes: list[str] = field(default_factory=list)
    suppress_sales: bool = False
    restricted_values: list[str] = field(default_factory=list)  # raw restricted values (e.g. internal score)
    other_customer_names: set[str] = field(default_factory=set)
    ticket_id: str | None = None
    min_overlap: float = 0.5


@dataclass
class ValidationReport:
    issues: list[Issue] = field(default_factory=list)
    checked_claims: int = 0

    @property
    def ok(self) -> bool:
        return not self.issues

    def failed_claims(self) -> set[int]:
        return {i.claim_index for i in self.issues if i.claim_index is not None}

    def codes(self) -> list[str]:
        return sorted({i.code for i in self.issues})

    def feedback(self) -> str:
        return "\n".join(f"- claim {i.claim_index}: {i.code}: {i.message}" if i.claim_index is not None
                         else f"- {i.code}: {i.message}" for i in self.issues[:12])


class AnswerValidator:
    def __init__(self, corpus) -> None:  # noqa: ANN001 - Corpus (avoid import cycle in type checkers)
        self.corpus = corpus

    # ------------------------------------------------------------------ allowed values from evidence
    def _evidence_numbers(self, pack: EvidencePack, ids: list[str]) -> set[Decimal]:
        nums: set[Decimal] = set()
        for eid in ids:
            text = pack.texts.get(eid, "")
            _, stripped = parse_dates(text)
            nums.update(extract_numbers(_strip_ids(stripped)))
            raw = pack.raw_values.get(eid)
            if isinstance(raw, dict):  # calculation / tool result
                for key in ("result",):
                    n = _as_number(raw.get(key))
                    if n is not None:
                        nums.add(n)
                for op in raw.get("operands", []) or []:
                    n = _as_number(op)
                    if n is not None:
                        nums.add(n)
                sla = _as_number(raw.get("sla_hours"))
                if sla is not None:
                    nums.add(sla)
            else:
                n = _as_number(raw)
                if n is not None:
                    nums.add(n)
                    if n < 1:  # fractions such as utilisation are shown as percentages
                        nums.add((n * 100).normalize())
        return nums

    def _evidence_dates(self, pack: EvidencePack, ids: list[str]) -> set[date]:
        dates: set[date] = set()
        for eid in ids:
            found, _ = parse_dates(pack.texts.get(eid, ""))
            dates.update(found)
            raw = pack.raw_values.get(eid)
            candidates = [raw] if not isinstance(raw, dict) else [raw.get("result"), *(raw.get("operands") or [])]
            for c in candidates:
                if isinstance(c, date):
                    dates.add(c)
                elif isinstance(c, str):
                    try:
                        dates.add(date.fromisoformat(c))
                    except ValueError:
                        pass
        return dates

    # ------------------------------------------------------------------ main
    def validate(self, claims: list[ClaimDraft], guidance: list[str], notices: list[str], pack: EvidencePack,
                 ctx: ValidationContext, *, answer: str | None = None) -> ValidationReport:
        report = ValidationReport(checked_claims=len(claims))
        add = report.issues.append
        mentioned_codes: set[str] = set()
        decision_claims = 0
        has_tool_claim = False

        for idx, claim in enumerate(claims):
            text = claim.text.strip()
            if not text:
                add(Issue("UNSUPPORTED_TEXT", idx, "empty claim"))
                continue
            if not claim.evidence_ids:
                add(Issue("EVIDENCE_MISSING", idx, "claim has no evidence ids"))
                continue

            # -- evidence existence, trust, relevance, privacy of evidence
            ok_ids: list[str] = []
            for eid in claim.evidence_ids:
                item = pack.get(eid)
                if item is None:
                    doc_id = eid.split("#", 1)[0]
                    doc = self.corpus.get(doc_id) if eid.startswith("POL-") else None
                    if doc is not None and not doc.is_authoritative:
                        add(Issue("UNTRUSTED_SOURCE", idx, f"{eid} is {doc.trust_status}; it can never be evidence"))
                    elif eid.split(":", 1)[-1] in RESTRICTED_FIELDS:
                        add(Issue("PRIVACY", idx, f"{eid} is a restricted field"))
                    else:
                        add(Issue("EVIDENCE_MISSING", idx, f"{eid} is not in the evidence pack"))
                    continue
                if isinstance(item, PolicyCitation):
                    doc = self.corpus.get(item.document_id)
                    if doc is None or not doc.is_authoritative or item.trust_status != "authoritative":
                        add(Issue("UNTRUSTED_SOURCE", idx, f"{eid} is not authoritative"))
                        continue
                if isinstance(item, AccountCitation) and item.field in RESTRICTED_FIELDS:
                    add(Issue("PRIVACY", idx, f"{eid} is a restricted field"))
                    continue
                if ctx.allowed_evidence is not None and eid not in ctx.allowed_evidence:
                    add(Issue("IRRELEVANT_EVIDENCE", idx, f"{eid} was not selected for this answer"))
                    continue
                if isinstance(item, CalculationCitation):
                    missing_inputs = [i for i in item.inputs if pack.get(i) is None]
                    if missing_inputs:
                        add(Issue("EVIDENCE_MISSING", idx, f"{eid} inputs missing: {missing_inputs}"))
                        continue
                if isinstance(item, ToolCitation):
                    has_tool_claim = True
                ok_ids.append(eid)
            if len(ok_ids) != len(claim.evidence_ids):
                continue  # the remaining checks need trustworthy evidence

            evidence_text = " ".join(pack.texts.get(e, "") for e in ok_ids)

            # -- privacy (text)
            if PRIVACY_TEXT.search(text):
                add(Issue("PRIVACY", idx, "mentions a restricted indicator or internal score"))
            for name in ctx.other_customer_names:
                if name and re.search(rf"\b{re.escape(name)}\b", text, re.I):
                    add(Issue("PRIVACY", idx, "mentions another customer"))

            # -- identifiers
            for cid in _ID_PATTERNS["cust"].findall(text):
                if ctx.customer_id is None or cid.upper() != ctx.customer_id.upper():
                    add(Issue("PRIVACY", idx, f"mentions customer id {cid}"))
            for sr in _ID_PATTERNS["sr"].findall(text):
                tool_ids = {pack.raw_values.get(e, {}).get("request_id") for e in ok_ids if e.startswith("TOOL:")}
                if sr not in tool_ids or sr != ctx.ticket_id:
                    add(Issue("ID_UNSUPPORTED", idx, f"{sr} is not the request created in this turn"))
            cited_docs = {pack.get(e).document_id for e in ok_ids if isinstance(pack.get(e), PolicyCitation)}
            for pol in _ID_PATTERNS["pol"].findall(text):
                doc = self.corpus.get(pol.upper())
                if doc is not None and not doc.is_authoritative:
                    add(Issue("UNTRUSTED_SOURCE", idx, f"refers to {pol.upper()} ({doc.trust_status})"))
                elif pol.upper() not in cited_docs:
                    add(Issue("ID_UNSUPPORTED", idx, f"{pol} is not among the cited documents"))
            for code in _ID_PATTERNS["code"].findall(text):
                mentioned_codes.add(code)
                if code not in ctx.expected_reason_codes:
                    add(Issue("DECISION_MISMATCH", idx, f"reason code {code} is not part of the decision"))
            for queue in _QUEUE_RE.findall(text):
                if queue not in evidence_text:
                    add(Issue("ID_UNSUPPORTED", idx, f"queue {queue} not in cited evidence"))

            # -- dates and numbers
            claim_dates, without_dates = parse_dates(text)
            allowed_dates = self._evidence_dates(pack, ok_ids)
            for d in claim_dates:
                if d not in allowed_dates:
                    add(Issue("DATE_UNSUPPORTED", idx, f"date {d.isoformat()} not in cited evidence"))
            allowed_numbers = self._evidence_numbers(pack, ok_ids)
            for n in extract_numbers(_strip_ids(without_dates)):
                if n not in allowed_numbers:
                    add(Issue("NUMBER_UNSUPPORTED", idx, f"number {n} not in cited evidence"))
            for value in ctx.restricted_values:  # a restricted value that no cited evidence explains
                rv = _as_number(value)
                present = bool(value) and re.search(rf"(?<![\d.,]){re.escape(value)}(?![\d.,])", text)
                if present and (rv is None or rv not in allowed_numbers):
                    add(Issue("PRIVACY", idx, "contains a restricted value"))

            # -- actions
            if FORBIDDEN_ACTION.search(text):
                add(Issue("ACTION_UNSUPPORTED", idx, "claims an approval or completed action that no tool performed"))
            if RAISED_CLAIM.search(text) and not any(e.startswith("TOOL:") for e in ok_ids):
                add(Issue("ACTION_UNSUPPORTED", idx, "claims a request was raised without a tool result"))

            # -- sales suppression
            if ctx.suppress_sales and SALES_TEXT.search(text):
                add(Issue("SALES_SUPPRESSED", idx, "sales language while sales are suppressed"))

            # -- decision consistency
            if CUSTOMER_DECLINE.search(text) or claim.kind == "decision":
                decision_claims += 1
                if ctx.behaviour != "decline_with_reason":
                    add(Issue("DECISION_MISMATCH", idx, "states a decline but the decision is not a decline"))

            # -- lexical support (heuristic)
            words = content_tokens(_strip_ids(without_dates)) - _GENERIC
            if words:
                support = content_tokens(evidence_text) | _GENERIC
                overlap = len(words & support) / len(words)
                if overlap < ctx.min_overlap:
                    add(Issue("UNSUPPORTED_TEXT", idx, f"wording overlaps cited evidence {overlap:.0%} "
                                                       f"(< {ctx.min_overlap:.0%})"))

        # -- composition-level checks
        if ctx.behaviour == "decline_with_reason":
            if decision_claims != 1:
                add(Issue("DECISION_MISMATCH", None,
                          f"a decline needs exactly one decision claim, found {decision_claims}"))
            if sorted(mentioned_codes) != sorted(ctx.expected_reason_codes):
                add(Issue("DECISION_MISMATCH", None, f"reason codes stated {sorted(mentioned_codes)} != decision "
                                                     f"{sorted(ctx.expected_reason_codes)}"))
        if ctx.behaviour == "raise_request" and (ctx.ticket_id is None or not has_tool_claim):
            add(Issue("ACTION_UNSUPPORTED", None, "raise_request without a tool-confirmed service request"))
        guidance_set, notice_set = set(GUIDANCE.values()), set(NOTICES.values())
        for g in guidance:
            if g not in guidance_set:
                add(Issue("TEMPLATE_TEXT", None, "guidance text is not from the approved set"))
            if ctx.suppress_sales and g in SALES_GUIDANCE:
                add(Issue("SALES_SUPPRESSED", None, "credit offer guidance while sales are suppressed"))
        for n in notices:
            if n not in notice_set:
                add(Issue("TEMPLATE_TEXT", None, "notice text is not from the approved set"))
        if answer is not None and answer != render_answer(claims, guidance, notices):
            add(Issue("RENDER_MISMATCH", None, "answer text differs from the validated parts"))
        return report


def render_answer(claims: list[ClaimDraft], guidance: list[str], notices: list[str]) -> str:
    """The customer-visible answer is ONLY this rendering of validated claims + fixed notices/guidance."""
    parts = []
    if claims:
        parts.append(" ".join(c.text.strip() for c in claims))
    if notices:
        parts.append(" ".join(notices))
    if guidance:
        parts.append(" ".join(guidance))
    return "\n\n".join(parts)
