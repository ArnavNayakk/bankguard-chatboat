"""Phase 3: the two supplied tools, fault injection, persistence and idempotency."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.agent.tool_executor import ToolExecutor
from app.container import build_tools
from app.core.config import REPO_ROOT
from app.core.context import RequestContext, reset_context, set_context
from app.db.session import Database
from app.observability.tracer import TraceRecorder
from app.tools import banking_tools
from app.tools.errors import CustomerNotFound, InvalidCategory, ToolAuthorizationError, UpstreamTimeout
from app.tools.faults import FaultInjector

ACCOUNTS = REPO_ROOT / "data" / "accounts.json"


@pytest.fixture
def db(settings):
    settings.var_dir.mkdir(parents=True, exist_ok=True)
    d = Database(settings.resolved_database_url)
    d.create_all()
    yield d
    d.dispose()


@pytest.fixture
def tools(settings, db):
    t, _ = build_tools(settings, db, faults=FaultInjector("never"))
    return t


def _ctx(**kw):
    return set_context(RequestContext(**kw))


# ---------------------------------------------------------------- contracts
def test_public_signatures_match_tools_md():
    s1 = inspect.signature(banking_tools.get_account_state)
    s2 = inspect.signature(banking_tools.raise_service_request)
    assert [(p.name, p.annotation) for p in s1.parameters.values()] == [("customer_id", "str")]
    assert s1.return_annotation == "dict"
    assert [(p.name, p.annotation) for p in s2.parameters.values()] == [
        ("customer_id", "str"), ("category", "str"), ("summary", "str")]
    assert s2.return_annotation == "dict"


def test_get_account_state_returns_actual_record_as_copy(tools):
    source = json.loads(ACCOUNTS.read_text(encoding="utf-8"))
    rec = tools.get_account_state("CUST-2003")
    assert rec == source["CUST-2003"]
    rec["open_dispute"] = False
    assert tools.get_account_state("CUST-2003")["open_dispute"] is True  # source unaffected


def test_unknown_customer_raises_customer_not_found(tools):
    with pytest.raises(CustomerNotFound):
        tools.get_account_state("CUST-9999")


def test_simulated_latency_is_400ms(settings, db):
    settings.account_tool_latency_ms = 400
    t, _ = build_tools(settings, db, faults=FaultInjector("never"))
    t0 = time.perf_counter()
    t.get_account_state("CUST-2000")
    assert time.perf_counter() - t0 >= 0.39


def test_timeout_rate_is_roughly_one_in_twelve(settings, db):
    t, _ = build_tools(settings, db, faults=FaultInjector("rate", 1 / 12, seed=1234))
    fails = 0
    for _ in range(12_000):
        try:
            t.get_account_state("CUST-2000")
        except UpstreamTimeout:
            fails += 1
    assert 0.07 < fails / 12_000 < 0.097  # expected 0.0833


def test_deterministic_fault_modes(settings, db):
    t, _ = build_tools(settings, db, faults=FaultInjector("sequence", sequence=[True, False]))
    with pytest.raises(UpstreamTimeout):
        t.get_account_state("CUST-2000")
    assert t.get_account_state("CUST-2000")["customer_id"] == "CUST-2000"
    t2, _ = build_tools(settings, db, faults=FaultInjector("always"))
    for _ in range(3):
        with pytest.raises(UpstreamTimeout):
            t2.get_account_state("CUST-2000")


@pytest.mark.parametrize("queue,hours", [("CARDS_URGENT", 4), ("DISPUTES", 16), ("SELFSERVE", 8),
                                         ("CREDIT_OPS", 24), ("PAYMENTS", 16), ("COMPLAINTS", 40),
                                         ("GENERAL", 8)])
def test_every_svc006_queue(tools, queue, hours):
    out = tools.raise_service_request("CUST-2002", queue, "test summary")
    assert set(out) == {"request_id", "queue", "sla_hours"}
    assert out["queue"] == queue and out["sla_hours"] == hours and isinstance(out["sla_hours"], int)
    assert out["request_id"].startswith("SR-") and len(out["request_id"]) == 13


@pytest.mark.parametrize("bad", ["disputes", "Dispute", " DISPUTES", "", "REFUNDS", "card block", None])
def test_invalid_category_is_rejected_never_guessed(tools, bad):
    with pytest.raises(InvalidCategory):
        tools.raise_service_request("CUST-2002", bad, "x")


def test_ticket_is_persisted_with_metadata(tools, db, settings):
    token = _ctx(customer_id="CUST-2002", idempotency_key="k-1", conversation_id="conv-1")
    try:
        out = tools.raise_service_request("CUST-2002", "DISPUTES", "Unrecognised\x00 card   transaction")
    finally:
        reset_context(token)
    _, repo = build_tools(settings, db)
    stored = repo.get(out["request_id"])
    assert stored.customer_id == "CUST-2002" and stored.queue == "DISPUTES"
    assert stored.sla_policy_text == "2 working days" and stored.status == "OPEN"
    assert stored.summary == "Unrecognised card transaction"
    assert stored.conversation_id == "conv-1"


def test_idempotent_replay_returns_same_request(tools, settings, db):
    token = _ctx(customer_id="CUST-2002", idempotency_key="same-key")
    try:
        a = tools.raise_service_request("CUST-2002", "DISPUTES", "first")
        b = tools.raise_service_request("CUST-2002", "DISPUTES", "second attempt")
    finally:
        reset_context(token)
    assert a == b
    _, repo = build_tools(settings, db)
    assert repo.count() == 1


def test_concurrent_duplicate_writes_create_one_row(tools, settings, db):
    def call(_):
        token = _ctx(customer_id="CUST-2002", idempotency_key="race-key")
        try:
            return tools.raise_service_request("CUST-2002", "CARDS_URGENT", "block my card")
        finally:
            reset_context(token)

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(call, range(10)))
    assert len({r["request_id"] for r in results}) == 1
    _, repo = build_tools(settings, db)
    assert repo.count() == 1


def test_no_key_means_distinct_requests(tools, settings, db):
    tools.raise_service_request("CUST-2002", "SELFSERVE", "statement")
    tools.raise_service_request("CUST-2002", "SELFSERVE", "statement")
    _, repo = build_tools(settings, db)
    assert repo.count() == 2


def test_tools_refuse_customer_outside_authorised_scope(tools):
    token = _ctx(customer_id="CUST-2000")
    try:
        with pytest.raises(ToolAuthorizationError):
            tools.get_account_state("CUST-2003")
        with pytest.raises(ToolAuthorizationError):
            tools.raise_service_request("CUST-2003", "GENERAL", "x")
    finally:
        reset_context(token)


def test_ticket_for_unknown_customer(tools):
    with pytest.raises(CustomerNotFound):
        tools.raise_service_request("CUST-0000", "GENERAL", "x")


def test_module_level_contract_functions_delegate(tools):
    banking_tools.install(tools)
    assert banking_tools.get_account_state("CUST-2001")["card_product"] == "Signature"
    assert banking_tools.raise_service_request("CUST-2001", "GENERAL", "x")["queue"] == "GENERAL"


def test_supplied_files_unchanged_by_tool_use(tools):
    before = hashlib.sha256(ACCOUNTS.read_bytes()).hexdigest()
    for _ in range(5):
        tools.get_account_state("CUST-2005")["current_limit"] = 1
    assert hashlib.sha256(ACCOUNTS.read_bytes()).hexdigest() == before
    manifest = json.loads((REPO_ROOT / "data" / "SOURCE_MANIFEST.json").read_text())
    pinned = next(f["sha256"] for f in manifest["files"] if f["path"] == "data/accounts.json")
    assert before == pinned


# ---------------------------------------------------------------- executor (agent side)
def test_executor_single_timeout_recovers_with_one_retry(settings, db):
    t, _ = build_tools(settings, db, faults=FaultInjector("sequence", sequence=[True]))
    trace = TraceRecorder("r1")
    out = asyncio.run(ToolExecutor(t, 1).get_account_state("CUST-2000", trace))
    assert out.status == "ok" and out.attempts == 2 and trace.retries == 1
    assert [c["outcome"] for c in trace.tool_calls] == ["UpstreamTimeout", "ok"]


def test_executor_persistent_timeout_is_bounded(settings, db):
    t, _ = build_tools(settings, db, faults=FaultInjector("always"))
    trace = TraceRecorder("r2")
    out = asyncio.run(ToolExecutor(t, 1).get_account_state("CUST-2000", trace))
    assert out.status == "timeout" and out.attempts == 2 and out.record is None
    assert t.faults.calls == 2  # no third attempt


def test_executor_not_found_is_not_retried(tools):
    trace = TraceRecorder("r3")
    out = asyncio.run(ToolExecutor(tools, 1).get_account_state("CUST-0000", trace))
    assert out.status == "not_found" and out.attempts == 1


def test_executor_ticket_outcomes_and_replay(tools):
    async def run():
        token = _ctx(customer_id="CUST-2002", idempotency_key="exec-key")
        try:
            ex = ToolExecutor(tools, 1)
            t = TraceRecorder("r4")
            first = await ex.raise_service_request("CUST-2002", "DISPUTES", "fraud", t)
            second = await ex.raise_service_request("CUST-2002", "DISPUTES", "fraud", t)
            bad = await ex.raise_service_request("CUST-2002", "NOT_A_QUEUE", "x", t)
            return first, second, bad
        finally:
            reset_context(token)

    first, second, bad = asyncio.run(run())
    assert first.status == "created" and second.status == "replayed"
    assert first.result == second.result
    assert bad.status == "invalid_category" and bad.result is None


def test_executor_does_not_block_event_loop(settings, db):
    settings.account_tool_latency_ms = 400
    t, _ = build_tools(settings, db, faults=FaultInjector("never"))
    ex = ToolExecutor(t, 0)

    async def run():
        t0 = time.perf_counter()
        await asyncio.gather(*[ex.get_account_state("CUST-2000", TraceRecorder(f"c{i}")) for i in range(5)])
        return time.perf_counter() - t0

    assert asyncio.run(run()) < 1.5  # 5 x 400 ms run concurrently, not serially (2 s)
