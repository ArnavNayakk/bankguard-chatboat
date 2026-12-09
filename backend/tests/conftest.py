"""Shared fixtures. Every test gets its own var_dir (fresh SQLite DB, index cache) under tmp_path, a
fixed business date and deterministic tool faults, so tests never touch the runtime database."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from app.core.config import REPO_ROOT, Settings

FIXED_DATE = date(2026, 12, 7)


def make_settings(tmp_path: Path, **overrides) -> Settings:
    base = dict(
        app_env="test",
        var_dir=tmp_path / "var",
        eval_runs_dir=tmp_path / "eval_runs",  # never write test runs into evaluations/results
        business_date=FIXED_DATE,
        account_tool_latency_ms=0,
        account_tool_timeout_rate=0.0,
        llm_primary_provider="mock",
        llm_secondary_provider="none",
        admin_token="test-admin-token",  # noqa: S106 - test-only value
        rate_limit_per_minute=1000,
        embedding_offline=True,
    )
    base.update(overrides)
    return Settings(_env_file=None, **base)  # type: ignore[call-arg]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT
