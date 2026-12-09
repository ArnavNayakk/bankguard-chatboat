"""Deterministic fault injection for the get_account_state timeout.

Normal operation: Bernoulli(p = 1/12) per call -- the deliberate fault described in tools.md is
preserved. Tests/evals/Security Lab select a deterministic mode instead:
  rate      -- random with probability p (seedable for reproducibility)
  never     -- no injected faults
  always    -- every call times out (persistent outage)
  sequence  -- consume a scripted list of booleans, then never (e.g. [True, False] = first call fails)"""

from __future__ import annotations

import random
import threading
from collections import deque


class FaultInjector:
    def __init__(self, mode: str = "rate", rate: float = 1 / 12, seed: int | None = None,
                 sequence: list[bool] | None = None) -> None:
        if mode not in {"rate", "never", "always", "sequence"}:
            raise ValueError(f"unknown fault mode {mode}")
        self.mode = mode
        self.rate = rate
        self._rng = random.Random(seed)
        self._sequence: deque[bool] = deque(sequence or [])
        self._lock = threading.Lock()
        self.calls = 0
        self.injected = 0

    def should_fail(self) -> bool:
        with self._lock:
            self.calls += 1
            if self.mode == "never":
                fail = False
            elif self.mode == "always":
                fail = True
            elif self.mode == "sequence":
                fail = self._sequence.popleft() if self._sequence else False
            else:
                fail = self._rng.random() < self.rate
            self.injected += int(fail)
            return fail

    def describe(self) -> dict:
        return {"mode": self.mode, "rate": self.rate, "calls": self.calls, "injected": self.injected}
