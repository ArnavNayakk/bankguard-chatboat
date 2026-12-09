"""Persistence for service requests with idempotency.

create_idempotent() guarantees at most one row per (customer_id, idempotency_key):
- an existing row is returned (replay) instead of inserting;
- a concurrent duplicate insert hits the UNIQUE constraint -> IntegrityError -> re-read the winner;
- an uncertain commit failure is resolved by *checking the stored outcome*, never by blind retry."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError

from app.core.errors import PersistenceError
from app.db.models import ServiceRequest
from app.db.session import Database

_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I ambiguity


def new_request_id() -> str:
    return "SR-" + "".join(secrets.choice(_ALPHABET) for _ in range(10))


@dataclass(frozen=True)
class StoredRequest:
    request_id: str
    customer_id: str
    queue: str
    intent_category: str
    summary: str
    sla_hours: int
    sla_policy_text: str
    status: str
    created_at: datetime
    conversation_id: str | None
    replayed: bool = False

    @classmethod
    def from_row(cls, row: ServiceRequest, replayed: bool = False) -> StoredRequest:
        return cls(row.id, row.customer_id, row.queue, row.intent_category, row.summary, row.sla_hours,
                   row.sla_policy_text, row.status, row.created_at, row.conversation_id, replayed)


class ServiceRequestRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def _find(self, customer_id: str, key: str) -> ServiceRequest | None:
        with self.db.session() as s:
            return s.scalars(select(ServiceRequest).where(ServiceRequest.customer_id == customer_id,
                                                          ServiceRequest.idempotency_key == key)).first()

    def create_idempotent(self, *, customer_id: str, queue: str, intent_category: str, summary: str,
                          sla_hours: int, sla_policy_text: str, idempotency_key: str,
                          correlation_id: str | None, conversation_id: str | None) -> StoredRequest:
        existing = self._find(customer_id, idempotency_key)
        if existing is not None:
            return StoredRequest.from_row(existing, replayed=True)
        row = ServiceRequest(id=new_request_id(), customer_id=customer_id, queue=queue,
                             intent_category=intent_category, summary=summary, sla_hours=sla_hours,
                             sla_policy_text=sla_policy_text, status="OPEN", idempotency_key=idempotency_key,
                             correlation_id=correlation_id, conversation_id=conversation_id)
        try:
            with self.db.session() as s:
                s.add(row)
            return StoredRequest.from_row(row)
        except IntegrityError:
            winner = self._find(customer_id, idempotency_key)
            if winner is None:  # pragma: no cover - constraint fired for another reason
                raise PersistenceError("integrity error without a stored duplicate") from None
            return StoredRequest.from_row(winner, replayed=True)
        except OperationalError as exc:
            # Uncertain outcome (e.g. lock/IO error around commit): check what was actually stored.
            stored = self._find(customer_id, idempotency_key)
            if stored is not None:
                return StoredRequest.from_row(stored, replayed=True)
            raise PersistenceError(f"service request not persisted: {exc.__class__.__name__}") from exc

    def get(self, request_id: str) -> StoredRequest | None:
        with self.db.session() as s:
            row = s.get(ServiceRequest, request_id)
            return StoredRequest.from_row(row) if row else None

    def list(self, *, customer_id: str | None, queue: str | None = None, search: str | None = None,
             limit: int = 20, offset: int = 0) -> tuple[list[StoredRequest], int]:
        stmt = select(ServiceRequest)
        if customer_id is not None:
            stmt = stmt.where(ServiceRequest.customer_id == customer_id)
        if queue:
            stmt = stmt.where(ServiceRequest.queue == queue)
        if search:
            like = f"%{search.strip()[:60]}%"  # bound parameter; never string-built SQL
            stmt = stmt.where(or_(ServiceRequest.id.ilike(like), ServiceRequest.summary.ilike(like)))
        with self.db.session() as s:
            total = s.scalar(select(func.count()).select_from(stmt.subquery())) or 0
            rows = s.scalars(stmt.order_by(ServiceRequest.created_at.desc()).limit(limit).offset(offset)).all()
            return [StoredRequest.from_row(r) for r in rows], int(total)

    def count(self) -> int:
        with self.db.session() as s:
            return int(s.scalar(select(func.count(ServiceRequest.id))) or 0)
