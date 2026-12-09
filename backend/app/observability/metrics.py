"""Operational metrics and trace queries over persisted traces (admin only).

Everything is computed from stored traces and spans; nothing is estimated or back-filled. With no data a
metric is `null` (the UI shows N/A), never 0. Percentiles use linear interpolation between closest ranks
(the numpy default). Sandbox traces (evaluation / Security Lab runs) are excluded unless asked for."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from app.core.clock import utcnow
from app.core.errors import InvalidInput, NotFound
from app.db.models import Span, Trace
from app.db.session import Database

WINDOWS = {"1h": timedelta(hours=1), "24h": timedelta(hours=24), "7d": timedelta(days=7), "all": None}
ERROR_STATUSES = {"error", "temporary_failure"}


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    xs = sorted(values)
    pos = (len(xs) - 1) * q / 100
    lo, hi = math.floor(pos), math.ceil(pos)
    value = xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)
    return round(value, 1)


def _rate(n: int, total: int) -> float | None:
    return round(n / total, 4) if total else None


def _since(window: str) -> datetime | None:
    if window not in WINDOWS:
        raise InvalidInput(f"unknown window {window}", public_message=f"window must be one of {sorted(WINDOWS)}")
    delta = WINDOWS[window]
    return utcnow() - delta if delta else None


def _trace_filter(stmt, since: datetime | None, include_sandbox: bool):  # noqa: ANN001, ANN202
    if since is not None:
        stmt = stmt.where(Trace.created_at >= since)
    if not include_sandbox:
        stmt = stmt.where(Trace.sandbox.is_(None))
    return stmt


def compute_metrics(db: Database, *, window: str = "24h", include_sandbox: bool = False) -> dict[str, Any]:
    since = _since(window)
    with db.session() as s:
        rows = s.scalars(_trace_filter(select(Trace), since, include_sandbox)).all()
        ids = [r.id for r in rows]
        spans = s.scalars(select(Span).where(Span.trace_id.in_(ids))).all() if ids else []
        traces = [(r.status, r.behaviour, r.intent, r.model_mode, r.latency_ms, r.fallback_used, r.retries,
                   r.validation_failures, r.tokens_in, r.tokens_out, r.usage_source, r.cost_estimate,
                   r.conversation_id, r.error_code, (r.summary or {}).get("llm_calls", []),
                   ((r.summary or {}).get("draft") or {}).get("source")) for r in rows]
        stage = [(sp.name, sp.duration_ms) for sp in spans]
    n = len(traces)
    latencies = [t[4] for t in traces]
    per_conv_cost: dict[str, float] = defaultdict(float)
    per_conv_turns: Counter[str] = Counter()
    unpriced = 0
    for t in traces:
        if t[12]:
            per_conv_turns[t[12]] += 1
        if t[11] is None:
            unpriced += 1
        elif t[12]:
            per_conv_cost[t[12]] += t[11]
    llm_outcomes: Counter[str] = Counter()
    llm_latency: list[float] = []
    for t in traces:
        for call in t[14]:
            llm_outcomes[str(call.get("outcome"))] += 1
            if call.get("outcome") == "ok" and isinstance(call.get("latency_ms"), int | float):
                llm_latency.append(float(call["latency_ms"]))
    by_stage: dict[str, list[float]] = defaultdict(list)
    for name, dur in stage:
        by_stage[name].append(dur)
    conv_costs = list(per_conv_cost.values())
    return {
        "window": window, "since": since.isoformat() if since else None, "include_sandbox": include_sandbox,
        "requests": n,
        "latency_ms": {"p50": percentile(latencies, 50), "p95": percentile(latencies, 95),
                       "p99": percentile(latencies, 99),
                       "mean": round(sum(latencies) / n, 1) if n else None,
                       "max": round(max(latencies), 1) if n else None},
        "status": dict(Counter(t[0] for t in traces)),
        "behaviour": dict(Counter(t[1] for t in traces if t[1])),
        "intent": dict(Counter(t[2] for t in traces if t[2])),
        "model_mode": dict(Counter(t[3] for t in traces)),
        "draft_source": dict(Counter(t[15] for t in traces if t[15])),
        "error_codes": dict(Counter(t[13] for t in traces if t[13])),
        "rates": {"error": _rate(sum(t[0] in ERROR_STATUSES for t in traces), n),
                  "degraded": _rate(sum(t[0] == "degraded" for t in traces), n),
                  "fallback": _rate(sum(bool(t[5]) for t in traces), n),
                  "retried": _rate(sum(t[6] > 0 for t in traces), n),
                  "validation_failed": _rate(sum(t[7] > 0 for t in traces), n)},
        "tokens": {"input": sum(t[8] for t in traces), "output": sum(t[9] for t in traces),
                   "usage_source": dict(Counter(t[10] for t in traces))},
        "llm_calls": {"outcomes": dict(llm_outcomes), "latency_ms_p50": percentile(llm_latency, 50),
                      "latency_ms_p95": percentile(llm_latency, 95)},
        "cost": {"total": round(sum(conv_costs), 8) if conv_costs else None,
                 "per_conversation_mean": round(sum(conv_costs) / len(conv_costs), 8) if conv_costs else None,
                 "per_conversation_p95": percentile(conv_costs, 95) if conv_costs else None,
                 "conversations": len(per_conv_turns),
                 "turns_per_conversation_mean": round(sum(per_conv_turns.values()) / len(per_conv_turns), 2)
                 if per_conv_turns else None,
                 "unpriced_turns": unpriced,
                 "note": "model API cost from config/pricing.json; infrastructure excluded; mock and local "
                         "models cost 0 by configuration"},
        "stages": {name: {"count": len(v), "p50_ms": percentile(v, 50), "p95_ms": percentile(v, 95)}
                   for name, v in sorted(by_stage.items())},
    }


# ============================================================================ trace queries
_LIST_FIELDS = ("id", "request_id", "conversation_id", "customer_id", "environment", "sandbox", "query_preview",
                "intent", "behaviour", "status", "model_mode", "latency_ms", "error_code", "fallback_used",
                "retries", "validation_failures", "tokens_in", "tokens_out", "cost_estimate")


def _row_view(r: Trace, fields: tuple[str, ...]) -> dict[str, Any]:
    out = {f: getattr(r, f) for f in fields}
    out["created_at"] = r.created_at.isoformat()
    return out


def list_traces(db: Database, *, limit: int = 50, offset: int = 0, status: str | None = None,
                intent: str | None = None, customer_id: str | None = None, conversation_id: str | None = None,
                error_code: str | None = None, include_sandbox: bool = False) -> dict[str, Any]:
    stmt = _trace_filter(select(Trace), None, include_sandbox)
    for col, value in ((Trace.status, status), (Trace.intent, intent), (Trace.customer_id, customer_id),
                       (Trace.conversation_id, conversation_id), (Trace.error_code, error_code)):
        if value:
            stmt = stmt.where(col == value)
    with db.session() as s:
        total = int(s.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
        rows = s.scalars(stmt.order_by(Trace.created_at.desc()).limit(limit).offset(offset)).all()
        return {"total": total, "limit": limit, "offset": offset,
                "items": [_row_view(r, _LIST_FIELDS) for r in rows]}


def get_trace(db: Database, trace_id: str) -> dict[str, Any]:
    with db.session() as s:
        row = s.get(Trace, trace_id)
        if row is None:
            raise NotFound("trace not found")
        spans = s.scalars(select(Span).where(Span.trace_id == trace_id).order_by(Span.start_ms, Span.id)).all()
        view = _row_view(row, _LIST_FIELDS + ("models_used", "prompt_versions", "usage_source", "cost_note",
                                              "tool_calls", "summary"))
        view["spans"] = [{"name": sp.name, "parent": sp.parent, "start_ms": sp.start_ms,
                          "duration_ms": sp.duration_ms, "status": sp.status, "attributes": sp.attributes}
                         for sp in spans]
        return view
