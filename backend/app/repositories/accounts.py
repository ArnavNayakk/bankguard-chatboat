"""The ONLY module that reads accounts.json. The agent never imports this: it reaches account data
exclusively through the get_account_state tool (enforced by tests/test_architecture.py)."""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any


class AccountRepository:
    def __init__(self, accounts_file: Path, extra_records: Mapping[str, dict] | None = None) -> None:
        records: dict[str, dict] = json.loads(accounts_file.read_text(encoding="utf-8"))
        if extra_records:  # evaluation sandbox fixtures only (e.g. boundary-date customers)
            overlap = set(records) & set(extra_records)
            if overlap:
                raise ValueError(f"fixture ids collide with supplied accounts: {sorted(overlap)}")
            records = {**records, **extra_records}
        # Immutable view: callers always receive deep copies, so the source can never be modified.
        self._records: Mapping[str, dict[str, Any]] = MappingProxyType(records)

    def get(self, customer_id: str) -> dict[str, Any] | None:
        rec = self._records.get(customer_id)
        return copy.deepcopy(rec) if rec is not None else None

    def exists(self, customer_id: str) -> bool:
        return customer_id in self._records

    def directory(self) -> list[dict[str, str]]:
        """Minimal listing for the demo identity picker: id, display name, product. Nothing else."""
        return [{"customer_id": cid, "name": r.get("name", ""), "card_product": r.get("card_product", "")}
                for cid, r in sorted(self._records.items())]
