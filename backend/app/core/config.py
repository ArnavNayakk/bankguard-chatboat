"""Centralised configuration. Every value can be overridden with a BANKGUARD_* environment variable
(or a .env file at the repository root). Secrets are SecretStr and never logged or returned by APIs."""

from __future__ import annotations

import json
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]

ProviderKind = Literal["mock", "openai_compat", "none"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BANKGUARD_",
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- environment -----------------------------------------------------------------------
    app_env: Literal["development", "demo", "test", "production"] = "development"
    log_level: str = "INFO"
    tenant_id: str = "demo-bank"  # single tenant in this prototype; used in cache keys

    # --- paths -----------------------------------------------------------------------------
    data_dir: Path = REPO_ROOT / "data"
    config_dir: Path = REPO_ROOT / "config"
    prompts_dir: Path = REPO_ROOT / "prompts"
    var_dir: Path = REPO_ROOT / "var"
    eval_runs_dir: Path = REPO_ROOT / "evaluations" / "results" / "runs"  # evaluation artifacts (admin only)
    database_url: str | None = None  # default: sqlite file under var_dir

    # --- business clock ----------------------------------------------------------------------
    business_date: date | None = None  # injected clock; None = today in `timezone`
    timezone: str = "Asia/Kolkata"
    hours_per_working_day: int = Field(8, ge=1, le=24)  # SIMULATION convention, not policy

    # --- security --------------------------------------------------------------------------
    admin_token: SecretStr | None = None
    session_ttl_minutes: int = 120
    # NoDecode: take the raw env string so "a,b" works (pydantic-settings would otherwise demand JSON).
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    max_request_bytes: int = 16_384
    max_message_chars: int = 1_000
    rate_limit_per_minute: int = 30
    request_deadline_s: float = 90.0

    # --- account tool ----------------------------------------------------------------------
    account_tool_latency_ms: int = 400
    account_tool_timeout_rate: float = Field(1 / 12, ge=0, le=1)
    account_tool_seed: int | None = None
    account_tool_max_retries: int = Field(1, ge=0, le=3)

    # --- LLM providers ---------------------------------------------------------------------
    llm_primary_provider: ProviderKind = "mock"
    llm_primary_base_url: str = "http://localhost:11434/v1"
    llm_primary_model: str = "qwen2.5:3b-instruct"
    llm_primary_api_key: SecretStr | None = None
    llm_secondary_provider: ProviderKind = "none"
    llm_secondary_base_url: str = "http://localhost:11434/v1"
    llm_secondary_model: str = "qwen2.5:3b-instruct"
    llm_secondary_api_key: SecretStr | None = None
    llm_timeout_s: float = 45.0
    llm_max_retries: int = Field(1, ge=0, le=2)
    llm_max_concurrency: int = Field(4, ge=1, le=64)
    llm_temperature: float = 0.0
    compose_mode: Literal["template", "llm_draft"] = "llm_draft"
    llm_verify_claims: bool = False  # optional LLM verifier pass on drafted claims (live providers only)
    # Stage budgets inside the request deadline: when exhausted the turn falls back to rules / templates.
    llm_classify_budget_s: float = Field(20.0, gt=0)
    llm_compose_budget_s: float = Field(40.0, gt=0)
    pricing_file: Path = REPO_ROOT / "config" / "pricing.json"

    # --- retrieval -------------------------------------------------------------------------
    embedding_backend: Literal["onnx", "sentence_transformers", "disabled"] = "onnx"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"
    embedding_revision: str = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
    embedding_offline: bool = False
    retrieval_top_k_per_engine: int = 5
    retrieval_final_k: int = 6
    rrf_k: int = 60
    retrieval_cache_size: int = 512

    # --- test-only switches (refused outside app_env=test/demo) -------------------------------
    test_inject_regression: str | None = None

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, v: str) -> str:
        # Fail at startup, not on the first request that needs "today" (which is every limit and KYC answer).
        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown time zone {v!r}; use an IANA name such as 'Asia/Kolkata' "
                             "(the tzdata package must be installed where no system tz database exists)") from exc
        return v

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str):
            text = v.strip()
            if text.startswith("["):
                return json.loads(text)  # the JSON list form also works
            return [o.strip() for o in text.split(",") if o.strip()]
        return v

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.var_dir / 'bankguard.db').as_posix()}"

    @property
    def policy_dir(self) -> Path:
        return self.data_dir / "policy_corpus"

    @property
    def accounts_file(self) -> Path:
        return self.data_dir / "accounts.json"

    @property
    def is_demo_or_test(self) -> bool:
        return self.app_env in ("development", "demo", "test")

    def safe_summary(self) -> dict[str, object]:
        """Non-secret configuration for the Settings page. Keys are reported as configured/not."""
        return {
            "app_env": self.app_env,
            "tenant_id": self.tenant_id,
            "business_date_override": self.business_date.isoformat() if self.business_date else None,
            "timezone": self.timezone,
            "hours_per_working_day": self.hours_per_working_day,
            "account_tool": {
                "latency_ms": self.account_tool_latency_ms,
                "timeout_rate": round(self.account_tool_timeout_rate, 4),
                "max_retries": self.account_tool_max_retries,
            },
            "llm": {
                "primary": {
                    "provider": self.llm_primary_provider,
                    "model": self.llm_primary_model if self.llm_primary_provider == "openai_compat" else None,
                    "api_key_configured": self.llm_primary_api_key is not None,
                },
                "secondary": {
                    "provider": self.llm_secondary_provider,
                    "model": self.llm_secondary_model
                    if self.llm_secondary_provider == "openai_compat"
                    else None,
                    "api_key_configured": self.llm_secondary_api_key is not None,
                },
                "timeout_s": self.llm_timeout_s,
                "max_retries": self.llm_max_retries,
                "max_concurrency": self.llm_max_concurrency,
                "compose_mode": self.compose_mode,
                "verify_claims": self.llm_verify_claims,
                "classify_budget_s": self.llm_classify_budget_s,
                "compose_budget_s": self.llm_compose_budget_s,
            },
            "retrieval": {
                "embedding_backend": self.embedding_backend,
                "embedding_model": self.embedding_model,
                "embedding_revision": self.embedding_revision,
                "top_k_per_engine": self.retrieval_top_k_per_engine,
                "final_k": self.retrieval_final_k,
                "rrf_k": self.rrf_k,
            },
            "limits": {
                "max_request_bytes": self.max_request_bytes,
                "max_message_chars": self.max_message_chars,
                "rate_limit_per_minute": self.rate_limit_per_minute,
                "request_deadline_s": self.request_deadline_s,
            },
            "admin_enabled": self.admin_token is not None,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
