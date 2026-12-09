"""Demo sessions: an opaque bearer token bound to ONE role and (for customers) ONE customer.

This is demo identity, not authentication (KNOWN_LIMITATIONS 9): anyone running the demo may pick a synthetic
customer. What it does guarantee server-side: every customer endpoint derives the customer from the session
(never from a request parameter), admin endpoints need an admin session, which needs the configured admin
token (compared in constant time), and only the SHA-256 of a token is stored."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import FeatureDisabled, Forbidden, NotFound
from app.db.models import DemoSession
from app.db.session import Database
from app.repositories.accounts import AccountRepository

Role = Literal["customer", "admin"]


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class SessionInfo:
    session_id: str  # sha256(token); the raw token is never stored or logged
    role: Role
    customer_id: str | None
    expires_at: datetime

    def public(self) -> dict:
        return {"role": self.role, "customer_id": self.customer_id, "expires_at": self.expires_at.isoformat()}


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)  # SQLite returns naive datetimes


class SessionService:
    def __init__(self, settings: Settings, db: Database, accounts: AccountRepository) -> None:
        self.settings = settings
        self.db = db
        self.accounts = accounts

    def _issue(self, role: Role, customer_id: str | None) -> tuple[str, SessionInfo]:
        token = secrets.token_urlsafe(32)
        expires = utcnow() + timedelta(minutes=self.settings.session_ttl_minutes)
        sid = token_hash(token)
        with self.db.session() as s:
            s.add(DemoSession(id=sid, role=role, customer_id=customer_id, expires_at=expires))
        return token, SessionInfo(sid, role, customer_id, expires)

    def create_customer_session(self, customer_id: str) -> tuple[str, SessionInfo]:
        if not self.accounts.exists(customer_id):
            raise NotFound("unknown demo customer", public_message="That demo customer does not exist.")
        return self._issue("customer", customer_id)

    def create_admin_session(self, presented: str) -> tuple[str, SessionInfo]:
        configured = self.settings.admin_token
        if configured is None or not configured.get_secret_value():
            raise FeatureDisabled("admin token not configured",
                                  public_message="Admin access is disabled: BANKGUARD_ADMIN_TOKEN is not set.")
        if not hmac.compare_digest(presented.encode(), configured.get_secret_value().encode()):
            raise Forbidden("admin token mismatch", public_message="The admin token is not valid.")
        return self._issue("admin", None)

    def resolve(self, token: str) -> SessionInfo | None:
        if not token or len(token) > 256:
            return None
        with self.db.session() as s:
            row = s.get(DemoSession, token_hash(token))
            if row is None or row.revoked or _aware(row.expires_at) <= utcnow():
                return None
            role: Role = "admin" if row.role == "admin" else "customer"
            return SessionInfo(row.id, role, row.customer_id, _aware(row.expires_at))

    def revoke(self, session_id: str) -> None:
        with self.db.session() as s:
            row = s.get(DemoSession, session_id)
            if row is not None:
                row.revoked = True
