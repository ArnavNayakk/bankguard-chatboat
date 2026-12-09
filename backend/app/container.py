"""Composition root: builds every long-lived component once at startup (FastAPI lifespan) and exposes
them through app.state.container. Tests build their own Container with overrides, which is how fault
injection, fixed clocks and sandbox databases are supplied without global state."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from app.agent.orchestrator import AgentOrchestrator
from app.agent.tool_executor import ToolExecutor
from app.agent.validator import AnswerValidator
from app.core.clock import BusinessClock
from app.core.config import Settings
from app.db.migrate import upgrade_to_head
from app.db.session import Database
from app.evaluation.jobs import EvalJobs
from app.llm.base import LLMProvider
from app.llm.mock import MockProvider
from app.llm.openai_compat import OpenAICompatProvider
from app.llm.pricing import PricingTable
from app.llm.prompts import PromptRegistry
from app.llm.router import LLMRouter
from app.policies.params import PolicyParams
from app.repositories.accounts import AccountRepository
from app.repositories.service_requests import ServiceRequestRepository
from app.retrieval.corpus import Corpus, load_corpus
from app.retrieval.embeddings import Embedder, EmbeddingUnavailable, build_embedder
from app.retrieval.governance import Governance
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.index import build_index
from app.security.jobs import LabJobs
from app.services.agent_service import AgentService
from app.services.policy_service import PolicyService
from app.services.session_service import SessionService
from app.tools import banking_tools
from app.tools.banking_tools import BankingTools
from app.tools.faults import FaultInjector
from app.tools.routing import RoutingTable

log = logging.getLogger("bankguard.container")


@dataclass
class Container:
    settings: Settings
    clock: BusinessClock
    db: Database
    corpus: Corpus
    governance: Governance
    retriever: HybridRetriever
    embedder: Embedder | None
    tools: BankingTools
    tool_executor: ToolExecutor
    service_requests: ServiceRequestRepository
    accounts: AccountRepository
    params: PolicyParams
    routing: RoutingTable
    prompts: PromptRegistry
    router: LLMRouter
    pricing: PricingTable
    validator: AnswerValidator
    orchestrator: AgentOrchestrator
    agent_service: AgentService
    sessions: SessionService
    policies: PolicyService
    lab_jobs: LabJobs
    eval_jobs: EvalJobs
    readiness: dict[str, Any] = field(default_factory=dict)
    extras: dict[str, Any] = field(default_factory=dict)

    def close(self) -> None:
        self.db.dispose()

    async def aclose(self) -> None:
        await self.lab_jobs.aclose()
        await self.eval_jobs.aclose()
        for provider in self.router.providers:
            close = getattr(provider, "aclose", None)
            if close is not None:
                await close()
        self.close()


def build_retrieval(settings: Settings, corpus: Corpus) -> tuple[HybridRetriever, Embedder | None, dict]:
    status: dict[str, Any]
    try:
        embedder: Embedder | None = build_embedder(settings.embedding_backend, settings.embedding_model,
                                                   settings.embedding_revision, settings.embedding_offline)
        status = {"ok": True, "critical": False, "model": embedder.model_id, "backend": embedder.backend}
    except EmbeddingUnavailable as exc:
        log.warning("semantic retrieval unavailable; BM25-only", extra={"data": {"error": str(exc)}})
        embedder = None
        status = {"ok": False, "critical": False, "reason": "semantic engine unavailable: BM25-only (degraded)"}
    index = build_index(corpus, embedder, settings.var_dir / "index")
    retriever = HybridRetriever(index, embedder, tenant_id=settings.tenant_id,
                                top_k_per_engine=settings.retrieval_top_k_per_engine,
                                final_k=settings.retrieval_final_k, rrf_k=settings.rrf_k,
                                cache_size=settings.retrieval_cache_size)
    status["index"] = index.build_info
    return retriever, embedder, status


def _provider(kind: str, name: str, base_url: str, model: str, api_key: Any, settings: Settings) -> LLMProvider | None:
    if kind == "mock":
        return MockProvider()
    if kind == "openai_compat":
        return OpenAICompatProvider(name, base_url, model, api_key.get_secret_value() if api_key else None,
                                    timeout_s=settings.llm_timeout_s, temperature=settings.llm_temperature,
                                    max_concurrency=settings.llm_max_concurrency)
    return None


def build_router(settings: Settings, prompts: PromptRegistry, *, primary: LLMProvider | None = None,
                 secondary: LLMProvider | None = None, use_settings: bool = True) -> LLMRouter:
    """Providers come from settings unless given explicitly (tests / Security Lab inject test doubles)."""
    if use_settings:
        primary = primary or _provider(settings.llm_primary_provider, "primary", settings.llm_primary_base_url,
                                       settings.llm_primary_model, settings.llm_primary_api_key, settings)
        secondary = secondary or _provider(settings.llm_secondary_provider, "secondary",
                                           settings.llm_secondary_base_url, settings.llm_secondary_model,
                                           settings.llm_secondary_api_key, settings)
    return LLMRouter(primary, secondary, prompts, timeout_s=settings.llm_timeout_s,
                     max_retries=settings.llm_max_retries)


def build_tools(settings: Settings, db: Database, *, faults: FaultInjector | None = None,
                extra_accounts: dict | None = None) -> tuple[BankingTools, ServiceRequestRepository]:
    requests = ServiceRequestRepository(db)
    tools = BankingTools(
        AccountRepository(settings.accounts_file, extra_accounts),
        requests,
        RoutingTable.from_rules(settings.config_dir / "rules_v1.json"),
        hours_per_working_day=settings.hours_per_working_day,
        latency_ms=settings.account_tool_latency_ms,
        faults=faults or FaultInjector("rate", settings.account_tool_timeout_rate, settings.account_tool_seed),
    )
    return tools, requests


def build_container(settings: Settings, *, run_migrations: bool = True, faults: FaultInjector | None = None,
                    extra_accounts: dict | None = None, install_tools: bool = True,
                    router: LLMRouter | None = None) -> Container:
    settings.var_dir.mkdir(parents=True, exist_ok=True)
    clock = BusinessClock(timezone=settings.timezone, fixed_date=settings.business_date)
    url = settings.resolved_database_url
    if run_migrations:
        upgrade_to_head(url)
    db = Database(url)
    if not run_migrations:
        db.create_all()

    corpus = load_corpus(settings.policy_dir, settings.config_dir / "trust_registry.json")
    governance = Governance(settings.config_dir / "policy_governance.json", corpus)
    retriever, embedder, embed_status = build_retrieval(settings, corpus)

    readiness: dict[str, Any] = {
        "database": {"ok": db.ping(), "critical": True},
        "corpus": {"ok": len(corpus.authoritative_ids()) > 0, "critical": True,
                   "documents": len(corpus.documents), "authoritative": len(corpus.authoritative_ids()),
                   "notes": corpus.problems},
        "embeddings": embed_status,
    }
    tools, requests = build_tools(settings, db, faults=faults, extra_accounts=extra_accounts)
    if install_tools:
        banking_tools.install(tools)  # module-level contract functions delegate to this instance
    executor = ToolExecutor(tools, max_read_retries=settings.account_tool_max_retries)

    gov_problems = governance.verify()
    # Non-critical: drift is handled per request (missing dependency -> UNAVAILABLE; unverified precedence ->
    # unresolved conflict -> referral), so the service degrades instead of going out of rotation.
    readiness["governance"] = {"ok": not gov_problems, "critical": False, "problems": gov_problems,
                               **({"reason": "governance drift: affected decisions refer or refuse"}
                                  if gov_problems else {})}

    params = PolicyParams(settings.config_dir / "rules_v1.json", corpus)
    # Drifted parameters make limit decisions UNAVAILABLE (safe refusal), so the service stays up but degraded.
    readiness["rules"] = {"ok": params.ok, "critical": False, "rules_version": params.rules_version,
                          "problems": params.problems,
                          **({"reason": "policy parameter drift: limit decisions unavailable"} if not params.ok
                             else {})}
    prompts = PromptRegistry(settings.prompts_dir)
    missing_prompts = sorted({"system", "intent", "compose", "verification"} - set(prompts.prompts))
    router = router or build_router(settings, prompts)
    readiness["prompts"] = {"ok": not missing_prompts, "critical": bool(router.providers),
                            "versions": prompts.versions(), "missing": missing_prompts}
    readiness["llm"] = {"ok": True, "critical": False, "mode": router.mode,
                        "providers": [{"name": p.name, "model": p.model, "mode": p.mode} for p in router.providers],
                        "note": "deterministic fallback is always available"}
    pricing = PricingTable(settings.pricing_file)
    validator = AnswerValidator(corpus)
    accounts = tools.accounts
    orchestrator = AgentOrchestrator(
        settings=settings, clock=clock, corpus=corpus, governance=governance, retriever=retriever, params=params,
        routing=tools.routing, executor=executor, router=router, validator=validator,
        customer_names={d["customer_id"]: d["name"] for d in accounts.directory()})
    return Container(settings=settings, clock=clock, db=db, corpus=corpus, governance=governance,
                     retriever=retriever, embedder=embedder, tools=tools, tool_executor=executor,
                     service_requests=requests, accounts=accounts, params=params, routing=tools.routing,
                     prompts=prompts, router=router, pricing=pricing, validator=validator,
                     orchestrator=orchestrator,
                     agent_service=AgentService(settings=settings, db=db, orchestrator=orchestrator, pricing=pricing),
                     sessions=SessionService(settings, db, accounts),
                     policies=PolicyService(corpus, governance, params, retriever.index.chunks),
                     lab_jobs=LabJobs(settings, db), eval_jobs=EvalJobs(settings, db),
                     readiness=readiness)
