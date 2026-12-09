"""Phase 1: configuration, migrations, health, middleware and error handling."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import inspect

from app.core.clock import BusinessClock, add_months, add_years, format_date
from app.core.logging import redact
from app.core.numbers import (
    extract_numbers,
    format_inr_grouping,
    format_multiple,
    format_percent,
    parse_requested_amount,
)
from app.db.migrate import upgrade_to_head
from app.main import create_app


def test_migrations_create_all_tables(settings):
    url = settings.resolved_database_url
    settings.var_dir.mkdir(parents=True, exist_ok=True)
    upgrade_to_head(url)
    from sqlalchemy import create_engine

    tables = set(inspect(create_engine(url)).get_table_names())
    expected = {"demo_sessions", "conversations", "messages", "service_requests", "traces", "spans",
                "evaluation_runs", "evaluation_case_results", "security_lab_runs", "alembic_version"}
    assert expected <= tables


def test_health_live_and_ready(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get("/health/live").json() == {"status": "alive"}
        r = client.get("/health/ready")
        assert r.status_code in (200, 503)
        body = r.json()
        assert body["checks"]["database"]["ok"] is True


def test_correlation_id_and_security_headers(settings):
    with TestClient(create_app(settings)) as client:
        r = client.get("/health/live", headers={"X-Request-ID": "abc12345-test"})
        assert r.headers["x-request-id"] == "abc12345-test"
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
        # Malformed ids are replaced, never reflected.
        r2 = client.get("/health/live", headers={"X-Request-ID": "<script>"})
        assert r2.headers["x-request-id"] != "<script>"


def test_body_size_limit(settings):
    settings.max_request_bytes = 100
    with TestClient(create_app(settings)) as client:
        r = client.post("/health/live", content=b"x" * 500, headers={"content-type": "application/json"})
        assert r.status_code == 413
        assert r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_unknown_route_has_structured_error(settings):
    with TestClient(create_app(settings)) as client:
        r = client.get("/nope")
        assert r.status_code == 404
        assert r.json()["error"]["code"] == "NOT_FOUND"
        assert "request_id" in r.json()["error"]


def test_safe_summary_never_contains_secrets(settings):
    summary = str(settings.safe_summary())
    assert "test-admin-token" not in summary
    assert "api_key_configured" in summary


def test_redaction_masks_restricted_fields_and_tokens():
    data = {"behavioural_score": 640, "vulnerable_flag": True, "name": "x",
            "nested": [{"api_key": "sk-abcdefghijklmnop"}], "note": "Bearer abc.def.ghi"}
    out = redact(data)
    assert out["behavioural_score"] == "[REDACTED]"
    assert out["vulnerable_flag"] == "[REDACTED]"
    assert out["nested"][0]["api_key"] == "[REDACTED]"
    assert "abc.def" not in out["note"]


def test_clock_and_calendar_arithmetic():
    assert BusinessClock(fixed_date=date(2026, 12, 7)).today() == date(2026, 12, 7)
    assert add_months(date(2026, 6, 19), 6) == date(2026, 12, 19)
    assert add_months(date(2026, 8, 31), 6) == date(2027, 2, 28)
    assert add_months(date(2027, 8, 31), 6) == date(2028, 2, 29)
    assert add_years(date(2016, 4, 2), 2) == date(2018, 4, 2)
    assert add_years(date(2024, 2, 29), 1) == date(2025, 2, 28)
    assert format_date(date(2026, 6, 19)) == "19 Jun 2026"


def test_unpinned_clock_resolves_the_configured_time_zone():
    # Found by the E2E run: every test and evaluation pins the date, so the real clock was never exercised,
    # and on Windows (no system tz database, tzdata not installed) every "today" raised ZoneInfoNotFoundError.
    today = BusinessClock(timezone="Asia/Kolkata").today()
    assert isinstance(today, date)
    assert abs((today - date.today()).days) <= 1


def test_unknown_time_zone_fails_at_settings_load():
    import pytest
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="unknown time zone"):
        Settings(timezone="Mars/Olympus_Mons", _env_file=None)
    assert Settings(timezone="Asia/Kolkata", _env_file=None).timezone == "Asia/Kolkata"


def test_cors_origins_from_environment_accept_comma_and_json_forms(monkeypatch):
    # Found by the Docker run: a plain BANKGUARD_CORS_ORIGINS value crashed startup, because the env source
    # JSON-decoded list fields before the comma-splitting validator could run.
    from app.core.config import Settings

    monkeypatch.setenv("BANKGUARD_CORS_ORIGINS", "http://localhost:8080, http://127.0.0.1:8080")
    assert Settings(_env_file=None).cors_origins == ["http://localhost:8080", "http://127.0.0.1:8080"]
    monkeypatch.setenv("BANKGUARD_CORS_ORIGINS", '["http://a.example"]')
    assert Settings(_env_file=None).cors_origins == ["http://a.example"]


def test_concurrent_migrations_do_not_race(tmp_path):
    # Found by the UI layout E2E: an evaluation run and a security-lab batch built sandbox databases at the
    # same time and alembic's global proxies raced (KeyError: 'script'), failing the lab batch.
    from concurrent.futures import ThreadPoolExecutor

    urls = [f"sqlite:///{(tmp_path / f'db{i}.sqlite').as_posix()}" for i in range(8)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(upgrade_to_head, urls))  # raises if any upgrade fails
    for url in urls:
        from sqlalchemy import create_engine

        engine = create_engine(url)
        assert "service_requests" in inspect(engine).get_table_names()
        engine.dispose()


def test_number_formatting_and_extraction():
    assert format_inr_grouping(150000) == "1,50,000"
    assert format_inr_grouping(162000) == "1,62,000"
    assert format_inr_grouping(1234567) == "12,34,567"
    assert format_inr_grouping(500) == "500"
    assert format_inr_grouping(Decimal("312.5")) == "312.50"
    assert format_percent(Decimal("0.035")) == "3.5%"
    assert format_percent(Decimal("0.40")) == "40%"
    assert format_multiple(Decimal("1.25")) == "1.25x"
    assert format_multiple(Decimal("2")) == "2.0x"
    nums = extract_numbers("Spend 1,62,000 vs 4,00,000; markup 3.5%; cap 1.25x; 3 lakh")
    assert nums == [Decimal("162000"), Decimal("400000"), Decimal("3.5"), Decimal("1.25"), Decimal("300000")]


def test_parse_requested_amount():
    assert parse_requested_amount("I want my credit limit increased to 3 lakh.") == Decimal("300000")
    assert parse_requested_amount("raise to 2,50,000 please") == Decimal("250000")
    assert parse_requested_amount("increase my limit") is None
