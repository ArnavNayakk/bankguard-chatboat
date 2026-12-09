"""Phase 11: cache keys and invalidation, no caching of account data, concurrent isolation, SSE streaming."""

from __future__ import annotations

import asyncio
import json
import shutil

import pytest
from fastapi.testclient import TestClient

from app.api.streaming import STAGES, stage_label
from app.container import build_container
from app.core.config import REPO_ROOT
from app.main import create_app
from app.repositories.accounts import AccountRepository
from app.retrieval.cache import LRUCache
from app.retrieval.corpus import load_corpus
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.index import build_index
from tests.conftest import make_settings

POLICY_DIR = REPO_ROOT / "data" / "policy_corpus"
REGISTRY = REPO_ROOT / "config" / "trust_registry.json"
QUERY = "late payment fee"


def _retriever(corpus, tmp_path, name: str, **kw) -> HybridRetriever:
    # BM25-only keeps these tests fast; the key logic is the same with embeddings.
    return HybridRetriever(build_index(corpus, None, tmp_path / name), None, **kw)


# ============================================================================ cache
def test_policy_change_makes_old_cache_entries_unreachable(tmp_path):
    original = load_corpus(POLICY_DIR, REGISTRY)
    copy = tmp_path / "corpus"
    shutil.copytree(POLICY_DIR, copy)
    target = copy / "POL-FEE-007_fees_and_charges.md"
    target.write_text(target.read_text(encoding="utf-8").replace("1,000", "1,200"), encoding="utf-8")
    edited = load_corpus(copy, REGISTRY)

    shared = LRUCache(64)  # as if the cache were shared (e.g. Redis): the KEY must separate versions
    before = _retriever(original, tmp_path, "a", tenant_id="bank-a")
    after = _retriever(edited, tmp_path, "b", tenant_id="bank-a")
    before.result_cache = after.result_cache = shared
    assert before.index.index_key != after.index.index_key
    assert not before.search(QUERY).cache_hit and before.search(QUERY).cache_hit
    assert not after.search(QUERY).cache_hit  # new corpus/trust version -> miss, never the stale result


def test_cache_keys_separate_tenants_and_retrieval_config(tmp_path):
    corpus = load_corpus(POLICY_DIR, REGISTRY)
    shared = LRUCache(64)
    a = _retriever(corpus, tmp_path, "a", tenant_id="bank-a")
    b = _retriever(corpus, tmp_path, "b", tenant_id="bank-b")
    tuned = _retriever(corpus, tmp_path, "c", tenant_id="bank-a", rrf_k=10)
    for r in (a, b, tuned):
        r.result_cache = shared
    assert not a.search(QUERY).cache_hit and a.search(QUERY).cache_hit
    assert not b.search(QUERY).cache_hit  # another tenant never reads bank-a's entry
    assert not tuned.search(QUERY).cache_hit  # a retrieval-config change is part of the key
    assert shared.stats()["size"] == 3


def test_account_data_is_read_fresh_every_turn(tmp_path):
    """Decisions use the account tool on every turn; nothing caches account state."""
    c = build_container(make_settings(tmp_path))
    try:
        calls = []
        original = c.tool_executor.get_account_state

        async def spy(customer_id, trace):
            calls.append(customer_id)
            return await original(customer_id, trace)

        c.tool_executor.get_account_state = spy  # type: ignore[method-assign]
        for _ in range(2):
            asyncio.run(c.agent_service.ask(customer_id="CUST-2001", message="What late fee applies to my balance?"))
        assert calls == ["CUST-2001", "CUST-2001"]
    finally:
        c.close()


# ============================================================================ concurrency
async def test_concurrent_turns_for_different_customers_stay_isolated(tmp_path):
    c = build_container(make_settings(tmp_path, account_tool_latency_ms=50))
    try:
        accounts = AccountRepository(c.settings.data_dir / "accounts.json")
        ids = ["CUST-2000", "CUST-2001", "CUST-2004", "CUST-2005", "CUST-2009"]
        results = await asyncio.gather(*[
            c.agent_service.ask(customer_id=cid, message="What late fee would apply to my current balance?")
            for cid in ids])
        for cid, res in zip(ids, results, strict=True):
            view = res.customer_view
            balances = [x["value"] for x in view["citations"] if x.get("field") == "statement_balance"]
            expected = f"{accounts.get(cid)['statement_balance']:,}"
            assert balances, cid
            # the cited balance is this customer's own (Indian grouping differs only above 1 lakh)
            assert balances[0].replace(",", "") == expected.replace(",", ""), (cid, balances)
            others = {accounts.get(o)["name"] for o in ids if o != cid}
            assert not any(name in view["answer"] for name in others)
        assert len({r.customer_view["conversation_id"] for r in results}) == len(ids)
    finally:
        c.close()


# ============================================================================ streaming (SSE)
@pytest.fixture(scope="module")
def client(tmp_path_factory):
    with TestClient(create_app(make_settings(tmp_path_factory.mktemp("sse")))) as c:
        yield c


def _login(client, customer_id="CUST-2001") -> dict:
    r = client.post("/api/v1/session", json={"customer_id": customer_id})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _events(text: str) -> list[tuple[str, dict]]:
    out = []
    for block in text.replace("\r\n", "\n").split("\n\n"):
        kind, data = None, []
        for line in block.split("\n"):
            if line.startswith("event:"):
                kind = line[6:].strip()
            elif line.startswith("data:"):
                data.append(line[5:].strip())
        if kind:
            out.append((kind, json.loads("\n".join(data))))
    return out


def test_stream_sends_stage_labels_then_the_validated_answer(client):
    headers = _login(client)
    r = client.post("/api/v1/agent/query/stream", json={"message": "What late fee applies to my balance?",
                                                        "client_request_id": "sse-1"}, headers=headers)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = _events(r.text)
    kinds = [k for k, _ in events]
    assert kinds[-1] == "result" and kinds.count("result") == 1 and "stage" in kinds
    labels = [d["stage"] for k, d in events if k == "stage"]
    assert len(labels) == len(set(labels))  # de-duplicated
    assert set(labels) <= {label for _, label in STAGES}  # fixed labels only: no text, numbers or data
    # every answered turn is validated, and that stage comes last: it must not be dropped when the turn ends
    assert labels[0] == "Checking your account" and labels[-1] == "Checking every statement against its source"
    result = events[-1][1]
    assert result["replayed"] is False and result["response"]["behaviour"] == "answer"
    assert "1,000" in result["response"]["answer"]
    # same shape as the non-streaming endpoint, and the same request id replays it
    again = client.post("/api/v1/agent/query", json={"message": "What late fee applies to my balance?",
                                                      "client_request_id": "sse-1"}, headers=headers).json()
    assert again["replayed"] is True and again["response"]["request_id"] == result["response"]["request_id"]
    assert set(again["response"]) == set(result["response"])


def test_stream_requires_a_customer_session_and_keeps_input_errors_as_http_errors(client):
    assert client.post("/api/v1/agent/query/stream", json={"message": "hi"}).status_code == 401
    headers = _login(client)
    too_long = client.post("/api/v1/agent/query/stream", json={"message": "fee " * 400}, headers=headers)
    assert too_long.status_code == 422 and too_long.json()["error"]["code"] == "INVALID_INPUT"
    other = _login(client, "CUST-2000")
    conv = client.post("/api/v1/agent/query", json={"message": "What is the forex markup?"},
                       headers=other).json()["response"]["conversation_id"]
    stolen = client.post("/api/v1/agent/query/stream", json={"message": "and the late fee?",
                                                             "conversation_id": conv}, headers=headers)
    assert stolen.status_code == 404  # another customer's conversation: not found, and no stream opened


def test_stage_labels_cover_the_pipeline_spans():
    assert stage_label("tool.get_account_state") == "Checking your account"
    assert stage_label("retrieval.targeted") == "Searching the bank's policies"
    assert stage_label("agent.validate_final") == "Checking every statement against its source"
    assert stage_label("security.quarantine_probe") is None  # internal stages are not announced
