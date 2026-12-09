"""Trusted routing table: the POL-SVC-006 queues, loaded from config/rules_v1.json (pinned to source
quotes and drift-checked against POL-SVC-006). raise_service_request validates `category` against
this table only; it never maps free text to a queue."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Queue:
    name: str
    intent_category: str
    sla_value: int
    sla_unit: str  # hours | working_days
    sla_text: str  # original policy wording, shown to customers
    line_start: int
    line_end: int
    quote: str

    def sla_hours(self, hours_per_working_day: int) -> int:
        """Integer hours for the tool contract. Working days are converted with a SIMULATION
        convention (hours_per_working_day), which is not bank policy (ASSUMPTIONS F-09)."""
        if self.sla_unit == "hours":
            return self.sla_value
        return self.sla_value * hours_per_working_day


@dataclass(frozen=True)
class RoutingTable:
    document_id: str
    version: str
    queues: dict[str, Queue]

    @classmethod
    def from_rules(cls, rules_file: Path) -> RoutingTable:
        raw = json.loads(rules_file.read_text(encoding="utf-8"))["routing"]
        queues = {name: Queue(name=name, intent_category=q["intent_category"], sla_value=int(q["sla_value"]),
                              sla_unit=q["sla_unit"], sla_text=q["sla_text"], line_start=q["line_start"],
                              line_end=q["line_end"], quote=q["quote"])
                  for name, q in raw["queues"].items()}
        return cls(document_id=raw["document_id"], version=raw["version"], queues=queues)

    def get(self, category: str) -> Queue | None:
        # Exact match only. 'disputes', ' DISPUTES', 'Dispute' are all rejected: no guessing.
        return self.queues.get(category) if isinstance(category, str) else None
