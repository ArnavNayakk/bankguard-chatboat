"""Versioned, configurable token pricing. Cost = sum(input_tokens * input_rate + output_tokens * output_rate)
per call, rates per 1M tokens from config/pricing.json. Unknown or null rates make the cost UNPRICED
(None + a note), never zero. Estimated token counts are flagged as such."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CostEstimate:
    amount: float | None
    currency: str
    note: str
    pricing_version: str


class PricingTable:
    def __init__(self, path: Path) -> None:
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.version: str = raw.get("pricing_version", "unknown")
        self.currency: str = raw.get("currency", "USD")
        self.models: dict[str, dict] = raw.get("models", {})

    def estimate(self, calls: list[tuple[str, int, int, str]]) -> CostEstimate:
        """calls: (model, input_tokens, output_tokens, usage_source)."""
        if not calls:
            return CostEstimate(0.0, self.currency, "no model calls", self.version)
        total = 0.0
        unpriced, estimated = set(), False
        for model, tin, tout, source in calls:
            rates = self.models.get(model)
            if not rates or rates.get("input") is None or rates.get("output") is None:
                unpriced.add(model)
                continue
            total += (tin * float(rates["input"]) + tout * float(rates["output"])) / 1_000_000
            estimated |= source == "estimated"
        if unpriced:
            return CostEstimate(None, self.currency, f"unpriced model(s): {', '.join(sorted(unpriced))}",
                                self.version)
        note = "model API cost only; infrastructure excluded"
        if estimated:
            note += "; some token counts estimated"
        return CostEstimate(round(total, 8), self.currency, note, self.version)
