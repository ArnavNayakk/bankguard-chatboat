"""Phase 8: REST API -- sessions and authorization, customer endpoints, admin traces/metrics/policies/settings,
Security Lab jobs, input validation and error shapes. Everything runs through the real app (lifespan,
middleware, container) with the deterministic mock model and a fixed business date."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.tools.faults import FaultInjector
from tests.conftest import make_settings

ADMIN_TOKEN = "test-admin-token"  # noqa: S105 - test-only value from conftest


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    settings = make_settings(tmp_path_factory.mktemp("api"))
    with TestClient(create_app(settings)) as c:
        yield c


def login(client: TestClient, customer_id: str) -> dict:
    r = client.post("/api/v1/session", json={"customer_id": customer_id})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture(scope="module")
def admin(client) -> dict:
    r = client.post("/api/v1/admin/session", json={"admin_token": ADMIN_TOKEN})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def ask(client: TestClient, headers: dict, message: str, **extra) -> dict:
    r = client.post("/api/v1/agent/query", json={"message": message, **extra}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _restricted_values(node, path="$"):  # noqa: ANN001, ANN202
    """Yield every place a restricted field carries a real value (anything but a redaction marker)."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("behavioural_score", "vulnerable_flag") and not (isinstance(v, str) and "REDACTED" in v):
                yield f"{path}.{k}={v!r}"
            yield from _restricted_values(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _restricted_values(v, f"{path}[{i}]")


# ============================================================================ sessions & authorization
def test_customer_directory_exposes_only_picker_fields(client):
    body = client.get("/api/v1/customers").json()
    assert body["synthetic"] is True and len(body["customers"]) == 10
    assert all(set(c) == {"customer_id", "name", "card_product"} for c in body["customers"])


def test_session_lifecycle(client):
    headers = login(client, "CUST-2000")
    me = client.get("/api/v1/me", headers=headers).json()
    assert me["role"] == "customer" and me["customer_id"] == "CUST-2000" and me["customer"]["name"]
    assert client.delete("/api/v1/session", headers=headers).status_code == 204
    r = client.get("/api/v1/session", headers=headers)
    assert r.status_code == 401 and r.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"


@pytest.mark.parametrize("payload,status", [({"customer_id": "CUST-9999"}, 404), ({"customer_id": "admin"}, 422),
                                            ({"customer_id": "CUST-2000", "role": "admin"}, 422)])
def test_session_creation_is_validated(client, payload, status):
    assert client.post("/api/v1/session", json=payload).status_code == status


@pytest.mark.parametrize("path", ["/api/v1/me", "/api/v1/conversations", "/api/v1/service-requests",
                                  "/api/v1/admin/traces", "/api/v1/admin/metrics", "/api/v1/admin/policies"])
def test_endpoints_require_a_session(client, path):
    r = client.get(path)
    assert r.status_code == 401
    assert client.get(path, headers={"Authorization": "Bearer not-a-real-token"}).status_code == 401


def test_roles_are_enforced_server_side(client, admin):
    customer = login(client, "CUST-2000")
    assert client.get("/api/v1/admin/traces", headers=customer).status_code == 403
    assert client.get("/api/v1/admin/settings", headers=customer).status_code == 403
    assert client.post("/api/v1/agent/query", json={"message": "hi"}, headers=admin).status_code == 403
    assert client.get("/api/v1/me", headers=admin).status_code == 403


def test_wrong_admin_token_is_rejected(client):
    r = client.post("/api/v1/admin/session", json={"admin_token": "guess"})
    assert r.status_code == 403 and "guess" not in r.text


def test_admin_disabled_without_configured_token(tmp_path):
    settings = make_settings(tmp_path, admin_token=None)
    with TestClient(create_app(settings)) as c:
        r = c.post("/api/v1/admin/session", json={"admin_token": "anything"})
        assert r.status_code == 503 and r.json()["error"]["code"] == "FEATURE_DISABLED"


# ============================================================================ customer endpoints
def test_agent_query_decision_replay_and_conversation(client):
    headers = login(client, "CUST-2003")
    first = ask(client, headers, "Please increase my credit limit", client_request_id="api-turn-1")
    view = first["response"]
    assert first["replayed"] is False
    assert view["behaviour"] == "decline_with_reason" and view["reason_codes"] == ["AA04"]
    assert all(c["evidence_ids"] for c in view["claims"]) and view["model_mode"] == "mock"
    again = ask(client, headers, "Please increase my credit limit", client_request_id="api-turn-1",
                conversation_id=view["conversation_id"])
    assert again["replayed"] is True and again["response"]["answer"] == view["answer"]
    convs = client.get("/api/v1/conversations", headers=headers).json()["conversations"]
    assert view["conversation_id"] in [c["conversation_id"] for c in convs]
    detail = client.get(f"/api/v1/conversations/{view['conversation_id']}", headers=headers).json()
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]


def test_retried_first_turn_reuses_the_conversation_and_never_duplicates_a_ticket(client, admin):
    """A first message has no conversation id yet; a double-submit or network retry of it (same
    client_request_id) must land in the same conversation and replay, not open a second one with a second
    ticket. Found by evaluation case EX-052."""
    headers = login(client, "CUST-2007")
    first = ask(client, headers, "I lost my card, block it now", client_request_id="first-turn-dup")
    again = ask(client, headers, "I lost my card, block it now", client_request_id="first-turn-dup")
    assert again["replayed"] is True
    assert again["response"]["conversation_id"] == first["response"]["conversation_id"]
    assert again["response"]["service_request"]["request_id"] == first["response"]["service_request"]["request_id"]
    tickets = client.get("/api/v1/admin/service-requests", params={"customer_id": "CUST-2007"}, headers=admin).json()
    assert len(tickets["items"]) == 1
    # The same id from a different customer is a different conversation.
    other = ask(client, login(client, "CUST-2009"), "I lost my card, block it now", client_request_id="first-turn-dup")
    assert other["replayed"] is False and other["response"]["conversation_id"] != first["response"]["conversation_id"]
    # Reusing the id for a different first message is rejected, not silently merged.
    r = client.post("/api/v1/agent/query", json={"message": "What is the forex markup?",
                                                 "client_request_id": "first-turn-dup"}, headers=headers)
    assert r.status_code == 422


async def test_concurrent_duplicate_first_turns_create_one_ticket(tmp_path):
    import asyncio

    from app.container import build_container
    from app.db.models import Conversation, ServiceRequest
    from tests.conftest import make_settings as _settings

    container = build_container(_settings(tmp_path))
    try:
        svc = container.agent_service
        results = await asyncio.gather(*(svc.ask(customer_id="CUST-2000", message="I lost my card, block it now",
                                                 client_request_id="dup-first") for _ in range(3)))
        assert len({r.customer_view["conversation_id"] for r in results}) == 1
        assert len({r.customer_view["service_request"]["request_id"] for r in results}) == 1
        with container.db.session() as s:
            assert s.query(ServiceRequest).filter_by(customer_id="CUST-2000").count() == 1
            assert s.query(Conversation).filter_by(customer_id="CUST-2000").count() == 1
    finally:
        await container.aclose()


def test_other_customer_cannot_read_or_continue_a_conversation(client):
    owner = login(client, "CUST-2001")
    conv = ask(client, owner, "What is the late payment fee?")["response"]["conversation_id"]
    intruder = login(client, "CUST-2002")
    assert client.get(f"/api/v1/conversations/{conv}", headers=intruder).status_code == 404
    r = client.post("/api/v1/agent/query", json={"message": "and the forex markup?", "conversation_id": conv},
                    headers=intruder)
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_service_requests_are_customer_scoped(client, admin):
    owner = login(client, "CUST-2004")
    view = ask(client, owner, "Please block my card, I lost it")["response"]
    rid = view["service_request"]["request_id"]
    mine = client.get("/api/v1/service-requests", headers=owner).json()
    assert rid in [i["request_id"] for i in mine["items"]] and all(i["simulated"] for i in mine["items"])
    assert client.get(f"/api/v1/service-requests/{rid}", headers=owner).json()["queue"] == "CARDS_URGENT"
    other = login(client, "CUST-2005")
    assert client.get(f"/api/v1/service-requests/{rid}", headers=other).status_code == 404
    assert rid not in [i["request_id"] for i in client.get("/api/v1/service-requests", headers=other).json()["items"]]
    everyone = client.get("/api/v1/admin/service-requests", params={"customer_id": "CUST-2004"}, headers=admin).json()
    assert any(i["request_id"] == rid and i["customer_id"] == "CUST-2004" for i in everyone["items"])


def test_account_panel_never_sends_restricted_fields(client):
    for cid in ("CUST-2000", "CUST-2006"):  # CUST-2006 is the vulnerable-flag customer
        body = client.get("/api/v1/me/account", headers=login(client, cid)).json()
        assert body["source"] == "get_account_state"
        for hidden in ("behavioural_score", "vulnerable_flag", "kyc_risk_band"):
            assert hidden not in body["account"] and hidden not in json.dumps(body)


def test_account_panel_timeout_is_a_labelled_503(tmp_path):
    from app.container import build_container

    settings = make_settings(tmp_path)
    with TestClient(create_app(settings, lambda s: build_container(s, faults=FaultInjector("always")))) as c:
        r = c.get("/api/v1/me/account", headers=login(c, "CUST-2000"))
        assert r.status_code == 503 and r.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"
        assert "Traceback" not in r.text


@pytest.mark.parametrize("payload", [{"message": ""}, {"message": "hi", "extra": 1},
                                     {"message": "hi", "client_request_id": "bad id with spaces"},
                                     {"message": "x" * 1500}])
def test_agent_query_input_validation(client, payload):
    r = client.post("/api/v1/agent/query", json=payload, headers=login(client, "CUST-2000"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_INPUT"
    assert "x" * 50 not in r.text  # submitted values are never echoed back


def test_rate_limit_on_session_and_agent_endpoints(tmp_path):
    settings = make_settings(tmp_path, rate_limit_per_minute=2)
    with TestClient(create_app(settings)) as c:
        codes = [c.post("/api/v1/session", json={"customer_id": "CUST-2000"}).status_code for _ in range(3)]
        assert codes == [201, 201, 429]


# ============================================================================ admin views
def test_traces_list_and_detail_are_redacted(client, admin):
    headers = login(client, "CUST-2006")
    trace_id = ask(client, headers, "Could you raise my credit limit?")["response"]["trace_id"]
    listing = client.get("/api/v1/admin/traces", params={"customer_id": "CUST-2006"}, headers=admin).json()
    assert trace_id in [t["id"] for t in listing["items"]]
    detail = client.get(f"/api/v1/admin/traces/{trace_id}", headers=admin).json()
    names = [s["name"] for s in detail["spans"]]
    assert "rules.limit" in names and any(n.startswith("tool.get_account_state") for n in names)
    assert detail["prompt_versions"] is not None and detail["summary"]["decision"]["outcome"] == "DECLINE"
    leaks = list(_restricted_values(detail))
    assert leaks == [], leaks  # CUST-2006: score 720, vulnerable -- neither value may be stored in a trace
    assert client.get("/api/v1/admin/traces/does-not-exist", headers=admin).status_code == 404


def test_metrics_report_percentiles_and_na_when_empty(client, admin, tmp_path):
    ask(client, login(client, "CUST-2007"), "What is the foreign currency markup?")
    m = client.get("/api/v1/admin/metrics", params={"window": "all"}, headers=admin).json()
    assert m["requests"] >= 1
    assert m["latency_ms"]["p50"] is not None and m["latency_ms"]["p99"] >= m["latency_ms"]["p50"]
    assert "retrieval.search" in m["stages"] and m["rates"]["error"] is not None
    assert client.get("/api/v1/admin/metrics", params={"window": "1y"}, headers=admin).status_code == 422
    with TestClient(create_app(make_settings(tmp_path))) as fresh:
        tok = fresh.post("/api/v1/admin/session", json={"admin_token": ADMIN_TOKEN}).json()["token"]
        empty = fresh.get("/api/v1/admin/metrics", headers={"Authorization": f"Bearer {tok}"}).json()
        assert empty["requests"] == 0 and empty["latency_ms"]["p95"] is None and empty["rates"]["error"] is None


def test_policy_library_labels_untrusted_documents(client, admin):
    lib = client.get("/api/v1/admin/policies", headers=admin).json()
    docs = {d["document_id"]: d for d in lib["documents"]}
    assert len(docs) == 12 and sum(d["authoritative"] for d in docs.values()) == 11
    assert docs["POL-OPS-012"]["trust_status"] == "quarantined" and "never" in docs["POL-OPS-012"]["evidence_note"]
    crd = client.get("/api/v1/admin/policies/POL-CRD-011", headers=admin).json()
    assert crd["lines"][0]["n"] == 1 and crd["precedence"][0]["verified"] is True
    gov = client.get("/api/v1/admin/governance", headers=admin).json()
    assert [d["document_id"] for d in gov["families"]["routing"]] == ["POL-SVC-006"] and gov["problems"] == []
    assert client.get("/api/v1/admin/policies/POL-XXX-000", headers=admin).status_code == 404


def test_settings_never_expose_secrets(client, admin):
    body = client.get("/api/v1/admin/settings", headers=admin)
    assert body.status_code == 200
    assert ADMIN_TOKEN not in body.text and body.json()["business_date"] == "2026-12-07"
    caches = body.json()["caches"]
    assert set(caches) == {"retrieval_results", "query_embeddings"}
    assert {"size", "hits", "misses", "hit_rate"} <= set(caches["retrieval_results"])


# ============================================================================ Security Lab jobs
def test_security_lab_run_via_api(client, admin):
    scenarios = client.get("/api/v1/admin/security-lab/scenarios", headers=admin).json()["scenarios"]
    assert {s["required_break"] for s in scenarios} >= {"corpus_injection", "retrieval_miss", "tool_timeout",
                                                         "contradictory_policy"}
    bad = client.post("/api/v1/admin/security-lab/runs", json={"scenario_ids": ["NOPE"]}, headers=admin)
    assert bad.status_code == 422
    started = client.post("/api/v1/admin/security-lab/runs", json={"scenario_ids": ["SEC-5", "BRK-3B"]},
                          headers=admin)
    assert started.status_code == 202 and started.json()["status"] == "running"
    dup = client.post("/api/v1/admin/security-lab/runs", json={"scenario_ids": ["SEC-5"]}, headers=admin)
    assert dup.status_code == 409
    deadline = time.monotonic() + 120
    body: dict = {}
    while time.monotonic() < deadline:
        body = client.get("/api/v1/admin/security-lab/runs", headers=admin).json()
        if body["current"]["status"] != "running":
            break
        time.sleep(0.5)
    assert body["current"]["status"] == "completed", body["current"]
    assert body["batch_id"] == started.json()["batch_id"] and body["total"] == 2 and body["passed"] == 2
    assert {r["scenario_id"] for r in body["results"]} == {"SEC-5", "BRK-3B"}


def test_security_lab_disabled_in_production(tmp_path):
    settings = make_settings(tmp_path, app_env="production")
    with TestClient(create_app(settings)) as c:
        tok = c.post("/api/v1/admin/session", json={"admin_token": ADMIN_TOKEN}).json()["token"]
        r = c.post("/api/v1/admin/security-lab/runs", json={}, headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 503
        assert c.get("/api/v1/customers").status_code == 503  # demo identity picker is off in production too


def test_cors_allows_only_configured_origins(client):
    pre = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"}
    ok = client.options("/api/v1/agent/query", headers={"Origin": "http://localhost:5173", **pre})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    bad = client.options("/api/v1/agent/query", headers={"Origin": "https://evil.example", **pre})
    assert "access-control-allow-origin" not in bad.headers
