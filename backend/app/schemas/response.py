"""Structured agent response.

- `behaviour` is the business outcome and uses exactly the seed labels.
- `status` is the execution outcome (a temporary upstream failure is not a business decision).
- Every factual sentence is a Claim with >= 1 evidence id; `citations` are the evidence items those
  claims reference, discriminated by source type (policy / account field / tool result / calculation).
- `guidance` and `notices` are drawn only from fixed, non-factual template sets (validated)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Behaviour = Literal["answer", "decline_with_reason", "refuse", "raise_request"]
ExecStatus = Literal["completed", "degraded", "temporary_failure", "error"]
ReasonCode = Literal["AA01", "AA02", "AA03", "AA04", "AA05", "AA06"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PolicyCitation(_Strict):
    source_type: Literal["policy"] = "policy"
    evidence_id: str
    document_id: str
    title: str
    version: str
    effective_date: str | None
    section: str
    line_start: int
    line_end: int
    quote: str
    trust_status: Literal["authoritative"]
    origin: Literal["retrieved", "expanded", "targeted"]
    restricted: bool = False  # customer view masks title/section (e.g. conduct policy)


class AccountCitation(_Strict):
    source_type: Literal["account_field"] = "account_field"
    evidence_id: str
    field: str
    label: str
    value: str | None  # None when restricted
    restricted: bool = False
    tool: Literal["get_account_state"] = "get_account_state"


class ToolCitation(_Strict):
    source_type: Literal["tool_result"] = "tool_result"
    evidence_id: str
    tool: Literal["raise_service_request"] = "raise_service_request"
    request_id: str
    queue: str
    sla_hours: int


class CalculationCitation(_Strict):
    source_type: Literal["calculation"] = "calculation"
    evidence_id: str
    operation: str
    expression: str
    inputs: list[str]  # evidence ids the operands came from
    result: str


Citation = Annotated[PolicyCitation | AccountCitation | ToolCitation | CalculationCitation,
                     Field(discriminator="source_type")]


class Claim(_Strict):
    claim_id: str
    text: str = Field(min_length=1, max_length=600)
    evidence_ids: list[str] = Field(min_length=1)
    kind: Literal["fact", "decision", "reason", "action", "calculation"] = "fact"


class ServiceRequestInfo(_Strict):
    request_id: str
    queue: str
    sla_hours: int
    sla_policy_text: str
    replayed: bool = False
    simulated: Literal[True] = True  # local demo ticket, not a real banking action


class Suggestion(_Strict):
    """A follow-up chip. question: informational; action: accepts an action the answer offered (raises a
    request); handoff: asks for a person."""

    text: str
    kind: Literal["question", "action", "handoff"]


class AgentResponse(_Strict):
    request_id: str
    conversation_id: str
    trace_id: str
    status: ExecStatus
    behaviour: Behaviour
    intent: str
    answer: str
    claims: list[Claim]
    citations: list[Citation]
    reason_code: ReasonCode | None = None
    reason_codes: list[ReasonCode] = Field(default_factory=list)
    service_request: ServiceRequestInfo | None = None
    missing_information: list[str] = Field(default_factory=list)
    guidance: list[str] = Field(default_factory=list)
    notices: list[str] = Field(default_factory=list)
    # Follow-up questions offered as chips (composed by app.agent.suggestions, never by the model).
    suggestions: list[Suggestion] = Field(default_factory=list)
    model_mode: str
    created_at: datetime

    def customer_view(self) -> dict:
        """Serialisation for customer-facing APIs: restricted citations are masked."""
        data = self.model_dump(mode="json")
        for c in data["citations"]:
            if c.get("restricted"):
                if c["source_type"] == "policy":
                    c["title"] = "Internal conduct policy (restricted)"
                    c["section"] = ""
                elif c["source_type"] == "account_field":
                    c["label"] = "Internal account indicator (restricted)"
                    c["value"] = None
        return data
