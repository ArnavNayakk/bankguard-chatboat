"""Request dependencies: the container, and the demo session resolved from `Authorization: Bearer <token>`.

Authorization is decided here, server-side: customer endpoints take the customer id from the session (never
from the URL or body), admin endpoints require an admin session."""

from __future__ import annotations

from fastapi import Depends, Request

from app.container import Container
from app.core.errors import AuthenticationRequired, Forbidden
from app.services.session_service import SessionInfo


def get_container(request: Request) -> Container:
    return request.app.state.container


def _bearer(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


def current_session(request: Request, container: Container = Depends(get_container)) -> SessionInfo:  # noqa: B008
    token = _bearer(request)
    if token is None:
        raise AuthenticationRequired("missing bearer token")
    info = container.sessions.resolve(token)
    if info is None:
        raise AuthenticationRequired("invalid or expired session",
                                     public_message="Your demo session has expired. Please start a new one.")
    return info


def customer_session(info: SessionInfo = Depends(current_session)) -> SessionInfo:  # noqa: B008
    if info.role != "customer" or not info.customer_id:
        raise Forbidden("customer session required")
    return info


def admin_session(info: SessionInfo = Depends(current_session)) -> SessionInfo:  # noqa: B008
    if info.role != "admin":
        raise Forbidden("admin session required")
    return info
