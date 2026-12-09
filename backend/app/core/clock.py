"""Injectable business clock. Policy outcomes that depend on 'today' (6-month bar, KYC overdue)
must use this, never date.today(), so evaluations are reproducible."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class BusinessClock:
    timezone: str = "Asia/Kolkata"
    fixed_date: date | None = None

    def today(self) -> date:
        if self.fixed_date is not None:
            return self.fixed_date
        return datetime.now(ZoneInfo(self.timezone)).date()

    @property
    def is_fixed(self) -> bool:
        return self.fixed_date is not None


def utcnow() -> datetime:
    return datetime.now(UTC)


def add_months(d: date, months: int) -> date:
    """Calendar-month arithmetic; clamps to month end (31-Aug + 6 = 28/29-Feb)."""
    month_index = d.month - 1 + months
    year = d.year + month_index // 12
    month = month_index % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def add_years(d: date, years: int) -> date:
    """Calendar-year arithmetic; 29-Feb clamps to 28-Feb in non-leap years."""
    return add_months(d, 12 * years)


def format_date(d: date) -> str:
    """Customer-facing date format, e.g. '19 Jun 2026'."""
    return f"{d.day} {d.strftime('%b')} {d.year}"
