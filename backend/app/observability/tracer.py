"""Per-request trace recorder.

Collects stage spans (name, start offset, duration, status, redacted attributes), tool calls, LLM
usage and errors for ONE agent request, then is persisted as a Trace + Spans. Attributes pass through
`redact()` so restricted account fields and secrets never reach storage. Span names follow an
OpenTelemetry-like convention (agent.classify, retrieval.search, tool.get_account_state, ...)."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from app.core.logging import redact


@dataclass
class SpanRecord:
    name: str
    start_ms: float
    duration_ms: float = 0.0
    status: str = "ok"
    parent: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)

    def set(self, **attrs: Any) -> None:
        self.attributes.update(attrs)


@dataclass
class LLMCallRecord:
    purpose: str  # classify | draft | repair
    provider: str
    model: str
    mode: str  # live | mock
    prompt_version: str
    prompt_hash: str
    input_tokens: int
    output_tokens: int
    usage_source: str  # provider | estimated | mock | none
    latency_ms: float
    outcome: str  # ok | error code
    fallback: bool = False


class TraceRecorder:
    def __init__(self, request_id: str, trace_id: str | None = None,
                 listener: Callable[[str], None] | None = None) -> None:
        self.trace_id = trace_id or str(uuid.uuid4())
        self.request_id = request_id
        # Told the NAME of each span as it starts (never attributes or data); used for SSE stage progress.
        self._listener = listener
        self._t0 = time.perf_counter()
        self._lock = threading.Lock()
        self.spans: list[SpanRecord] = []
        self.tool_calls: list[dict[str, Any]] = []
        self.llm_calls: list[LLMCallRecord] = []
        self.errors: list[str] = []
        self.retries = 0
        self.fallback_used = False
        self.validation_failures = 0

    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self._t0) * 1000

    @contextmanager
    def span(self, name: str, parent: str | None = None, **attrs: Any) -> Iterator[SpanRecord]:
        rec = SpanRecord(name=name, start_ms=round(self.elapsed_ms(), 3), parent=parent, attributes=dict(attrs))
        if self._listener is not None:
            try:
                self._listener(name)
            except Exception:  # noqa: BLE001, S110 -- progress reporting must never break a turn
                pass
        started = time.perf_counter()
        try:
            yield rec
        except BaseException as exc:
            rec.status = "error"
            rec.attributes.setdefault("error", exc.__class__.__name__)
            raise
        finally:
            rec.duration_ms = round((time.perf_counter() - started) * 1000, 3)
            rec.attributes = redact(rec.attributes)
            with self._lock:
                self.spans.append(rec)

    def record_tool(self, **call: Any) -> None:
        with self._lock:
            self.tool_calls.append(redact(call))

    def record_llm(self, call: LLMCallRecord) -> None:
        with self._lock:
            self.llm_calls.append(call)
            if call.fallback:
                self.fallback_used = True

    def error(self, code: str) -> None:
        with self._lock:
            if code not in self.errors:
                self.errors.append(code)

    @property
    def tokens_in(self) -> int:
        return sum(c.input_tokens for c in self.llm_calls)

    @property
    def tokens_out(self) -> int:
        return sum(c.output_tokens for c in self.llm_calls)

    def usage_source(self) -> str:
        sources = {c.usage_source for c in self.llm_calls}
        if not sources:
            return "none"
        return sources.pop() if len(sources) == 1 else "mixed"
