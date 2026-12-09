"""Evidence pack: the only things a claim may cite.

Policy evidence can only be created for line spans inside a chunk that is *available* for this request:
retrieved by hybrid search, added by governed dependency expansion, or found by a topic-targeted retrieval.
So if retrieval misses a needed policy (and expansion does not cover it), the fact is simply not citable and
the answer degrades to a refusal -- retrieval is load-bearing, not decorative.

Quarantined / untrusted documents can never become evidence (enforced here and again in the validator)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from app.core.clock import format_date
from app.core.numbers import format_inr_grouping
from app.retrieval.chunker import Chunk
from app.retrieval.corpus import Corpus
from app.schemas.response import AccountCitation, CalculationCitation, PolicyCitation, ToolCitation

# Fields whose VALUES are never shown to customers (or to the LLM). Decisions may still depend on them.
RESTRICTED_FIELDS = {"behavioural_score", "vulnerable_flag"}
# Fields projected into LLM-visible facts (minimal context).
FIELD_LABELS = {
    "customer_id": "Customer ID", "name": "Name", "card_product": "Card product",
    "current_limit": "Current credit limit",
    "statement_balance": "Statement balance", "minimum_due": "Minimum amount due", "due_date": "Payment due date",
    "card_year_spend": "Card-year spend", "open_dispute": "Open dispute on account",
    "last_limit_increase_date": "Last limit increase date", "kyc_last_done": "KYC last completed",
    "kyc_risk_band": "KYC review category", "months_repayment_history": "Months of repayment history",
    "avg_utilisation_3m": "Average utilisation (last 3 months)",
}


def display_value(fld: str, value: Any) -> str:
    if value is None:
        return "none on record"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if fld in ("current_limit", "statement_balance", "minimum_due", "card_year_spend"):
        return format_inr_grouping(Decimal(str(value)))
    if fld == "avg_utilisation_3m":
        return f"{(Decimal(str(value)) * 100).normalize():f}%"
    if fld in ("due_date", "last_limit_increase_date", "kyc_last_done"):
        try:
            return format_date(date.fromisoformat(str(value)))
        except ValueError:
            return str(value)
    return str(value)


@dataclass
class EvidencePack:
    corpus: Corpus
    available_chunks: dict[str, tuple[Chunk, str]] = field(default_factory=dict)  # chunk_id -> (chunk, origin)
    items: dict[str, Any] = field(default_factory=dict)  # evidence_id -> citation model
    texts: dict[str, str] = field(default_factory=dict)  # evidence_id -> text used for support checks
    raw_values: dict[str, Any] = field(default_factory=dict)  # evidence_id -> raw value (account/tool/calc)
    _calc_seq: int = 0

    # ------------------------------------------------------------------ availability
    def make_available(self, chunk: Chunk, origin: str) -> None:
        if chunk.trust_status != "authoritative":
            return  # quarantined/untrusted chunks never become citable
        if chunk.chunk_id not in self.available_chunks:
            self.available_chunks[chunk.chunk_id] = (chunk, origin)

    def available_documents(self) -> set[str]:
        return {c.document_id for c, _ in self.available_chunks.values()}

    def _chunk_for(self, document_id: str, start: int, end: int) -> tuple[Chunk, str] | None:
        for chunk, origin in self.available_chunks.values():
            if chunk.document_id == document_id and chunk.line_start <= start and end <= chunk.line_end:
                return chunk, origin
        return None

    # ------------------------------------------------------------------ policy
    def cite_policy(self, document_id: str, start: int, end: int | None = None, *,
                    restricted: bool = False) -> str | None:
        end = end or start
        found = self._chunk_for(document_id, start, end)
        doc = self.corpus.get(document_id)
        if found is None or doc is None or not doc.is_authoritative:
            return None
        chunk, origin = found
        eid = f"{document_id}#L{start}" if start == end else f"{document_id}#L{start}-{end}"
        if eid not in self.items:
            quote = doc.line_text(start, end)
            self.items[eid] = PolicyCitation(
                evidence_id=eid, document_id=document_id, title=doc.title, version=doc.version,
                effective_date=doc.effective_date.isoformat() if doc.effective_date else None,
                section=chunk.section, line_start=start, line_end=end, quote=quote, trust_status="authoritative",
                origin=origin, restricted=restricted)
            self.texts[eid] = quote
        elif restricted:
            self.items[eid] = self.items[eid].model_copy(update={"restricted": True})
        return eid

    # ------------------------------------------------------------------ account
    def cite_account(self, account: dict, fld: str) -> str | None:
        if fld not in account:
            return None
        eid = f"ACCT:{fld}"
        if eid not in self.items:
            restricted = fld in RESTRICTED_FIELDS
            value = None if restricted else display_value(fld, account[fld])
            label = FIELD_LABELS.get(fld, fld)
            self.items[eid] = AccountCitation(evidence_id=eid, field=fld, label=label, value=value,
                                              restricted=restricted)
            self.texts[eid] = f"{label}: {value}" if value is not None else label
            self.raw_values[eid] = account[fld]
        return eid

    def cite_restricted_indicator(self) -> str:
        """Generic restricted account indicator: the decision used a restricted field, value withheld."""
        eid = "ACCT:restricted_indicator"
        if eid not in self.items:
            self.items[eid] = AccountCitation(evidence_id=eid, field="restricted_indicator",
                                              label="Internal account indicator", value=None, restricted=True)
            self.texts[eid] = "Internal account indicator (restricted)"
        return eid

    # ------------------------------------------------------------------ tool result
    def cite_ticket(self, result: dict) -> str:
        eid = "TOOL:raise_service_request"
        self.items[eid] = ToolCitation(evidence_id=eid, request_id=result["request_id"], queue=result["queue"],
                                       sla_hours=int(result["sla_hours"]))
        self.texts[eid] = f"Service request {result['request_id']} raised in queue {result['queue']}"
        self.raw_values[eid] = dict(result)
        return eid

    # ------------------------------------------------------------------ calculation
    def cite_calculation(self, operation: str, operands: list[Any], inputs: list[str], result: Any,
                         expression: str) -> str:
        self._calc_seq += 1
        eid = f"CALC:{self._calc_seq}"
        shown = result if isinstance(result, str) else (format_date(result) if isinstance(result, date)
                                                       else format_inr_grouping(result))
        self.items[eid] = CalculationCitation(evidence_id=eid, operation=operation, expression=expression,
                                              inputs=inputs, result=shown)
        self.texts[eid] = f"{expression} = {shown}"
        self.raw_values[eid] = {"operation": operation, "operands": operands, "result": result}
        return eid

    def get(self, eid: str) -> Any:
        return self.items.get(eid)
