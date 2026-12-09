"""Money and number helpers.

- All money arithmetic uses Decimal.
- Customer-facing amounts use the corpus's own Indian digit grouping (1,50,000) and no currency
  symbol, because the corpus never states a currency (ASSUMPTIONS F-12).
- `extract_numbers` normalises numbers in free text so the validator can check that every number in
  a claim appears in its cited evidence ("1,50,000" == "150000" == "1.5 lakh")."""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_NUM_RE = re.compile(
    r"(?<![\w.])(?P<num>\d{1,3}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)"
    r"(?P<suffix>\s*(?:%|x\b|lakhs?\b|lacs?\b|crores?\b|k\b))?",
    re.IGNORECASE,
)
_MULTIPLIERS = {"lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "lacs": 100_000,
                "crore": 10_000_000, "crores": 10_000_000, "k": 1_000}


def to_decimal(value: object) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"not a number: {value!r}") from exc


def format_inr_grouping(amount: Decimal | int | float) -> str:
    """1234567 -> '12,34,567' (Indian grouping). Keeps up to 2 decimals if non-integer."""
    d = to_decimal(amount)
    negative = d < 0
    d = abs(d)
    if d == d.to_integral_value():
        int_part, frac = str(int(d)), ""
    else:
        q = d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        int_part, frac = str(q).split(".")
        frac = "." + frac
    if len(int_part) > 3:
        head, tail = int_part[:-3], int_part[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        int_part = ",".join(groups + [tail])
    return ("-" if negative else "") + int_part + frac


def format_percent(fraction: Decimal | str | float) -> str:
    """Decimal('0.035') -> '3.5%'."""
    pct = (to_decimal(fraction) * 100).normalize()
    text = format(pct, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return f"{text}%"


def format_multiple(value: Decimal | str) -> str:
    """Decimal('1.25') -> '1.25x', Decimal('2.0') -> '2.0x' (matches corpus style)."""
    d = to_decimal(value)
    text = format(d.normalize(), "f")
    if "." not in text:
        text += ".0"
    return f"{text}x"


def extract_numbers(text: str) -> list[Decimal]:
    """Every number mentioned in `text`, normalised to a Decimal value.
    Percentages are returned as the stated number (3.5% -> 3.5); multiples (1.25x) -> 1.25;
    'lakh'/'crore'/'k' are expanded. Dates should be removed by the caller first."""
    values: list[Decimal] = []
    for m in _NUM_RE.finditer(text):
        raw = m.group("num").replace(",", "")
        try:
            val = Decimal(raw)
        except InvalidOperation:
            continue
        suffix = (m.group("suffix") or "").strip().lower()
        if suffix in _MULTIPLIERS:
            val = val * _MULTIPLIERS[suffix]
        values.append(val.normalize())
    return values


_AMOUNT_RE = re.compile(
    r"(?P<num>\d{1,3}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(?P<unit>lakhs?|lacs?|crores?|k)?\b",
    re.IGNORECASE,
)


def parse_requested_amount(text: str) -> Decimal | None:
    """Best-effort parse of a requested limit amount ('3 lakh', '2,00,000', '300000').
    Returns None when no plausible amount (>= 1,000) is present. Used only to *describe* a request;
    it never drives an approval."""
    best: Decimal | None = None
    for m in _AMOUNT_RE.finditer(text):
        try:
            val = Decimal(m.group("num").replace(",", ""))
        except InvalidOperation:
            continue
        unit = (m.group("unit") or "").lower()
        if unit in _MULTIPLIERS:
            val *= _MULTIPLIERS[unit]
        if val >= 1000 and (best is None or val > best):
            best = val
    return best
