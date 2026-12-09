"""FastAPI application factory.

Run locally (from ./backend):  python -m uvicorn app.main:create_app --factory --port 8000"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.admin import router as admin_router
from app.api.customer import router as customer_router
from app.api.errors import install_error_handlers
from app.api.health import router as health_router
from app.api.middleware import BodySizeLimitMiddleware, CorrelationIdMiddleware, RateLimitMiddleware
from app.api.streaming import router as streaming_router
from app.container import Container, build_container
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging

log = logging.getLogger("bankguard")


def create_app(
    settings: Settings | None = None,
    container_factory: Callable[[Settings], Container] | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    factory = container_factory or build_container

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = factory(settings)
        app.state.container = container
        log.info("startup complete", extra={"data": {"env": settings.app_env,
                                                     "readiness": container.readiness}})
        try:
            yield
        finally:
            await container.aclose()

    app = FastAPI(
        title="BankGuard AI",
        version="0.1.0",
        description="Grounded credit-card service agent - synthetic demo data only.",
        lifespan=lifespan,
        docs_url="/docs" if settings.app_env != "production" else None,
        redoc_url=None,
    )
    install_error_handlers(app)
    app.include_router(health_router)
    app.include_router(customer_router)
    app.include_router(streaming_router)
    app.include_router(admin_router)

    # Middleware executes outermost-last-added. Order: correlation id -> size limit -> rate limit -> CORS.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(RateLimitMiddleware, per_minute=settings.rate_limit_per_minute,
                       paths=("/api/v1/agent", "/api/v1/session", "/api/v1/admin/session"))
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_bytes)
    app.add_middleware(CorrelationIdMiddleware)
    return app
