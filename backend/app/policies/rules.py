"""Deterministic banking rules (rules-v1). Generic: driven only by account fields and pinned policy
parameters -- no customer ids, no seed questions.

Each check returns SATISFIED / VIOLATED / UNKNOWN:
- a *mandatory decline* check is VIOLATED when its decline condition holds;
- an *eligibility* check is VIOLATED when the criterion is not met;
- UNKNOWN when an input is absent or a parameter has drifted. UNKNOWN never becomes approval.

There is no APPROVE outcome: the supplied data lacks income, debt-burden, delinquency, statement-cycle
and bureau data, and no tool can change a limit. The best outcome is a referral."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from app.core.clock import add_months, add_years
from app.policies.params import ParameterDrifted, PolicyParams


class Outcome(StrEnum):
    SATISFIED = "SATISFIED"
    VIOLATED = "VIOLATED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class PolicyRef:
    document_id: str
    line_start: int
    line_end: int


@dataclass
class RuleResult:
    rule_id: str
    description: str
    outcome: Outcome
    refs: list[PolicyRef]
    inputs: dict = field(default_factory=dict)  # field -> value (internal; redacted before display)
    internal_reason: str | None = None  # set when VIOLATED
    detail: str = ""


class LimitOutcome(StrEnum):
    DECLINE = "DECLINE"  # >= 1 mandatory decline violated
    REFER_THIN_FILE = "REFER_THIN_FILE"  # CRD-003 path: cap 1.25x, credit officer, no auto-decision
    REFER_REVIEW = "REFER_REVIEW"  # an eligibility criterion failed with no approved reason code
    REFER_STANDARD = "REFER_STANDARD"  # nothing failed, but required inputs are unknown
    REFER_CONFLICT = "REFER_CONFLICT"  # unresolved policy conflict -> human referral
    UNAVAILABLE = "UNAVAILABLE"  # mandatory policy missing / parameters drifted


@dataclass
class LimitDecision:
    outcome: LimitOutcome
    mandatory: list[RuleResult]
    eligibility: list[RuleResult]
    thin_file: RuleResult | None
    decline_reasons: list[str]  # internal reasons of violated mandatory checks
    reason_codes: list[str]  # approved GOV-009 codes for customer-observable reasons (ordered)
    unmapped_reasons: list[str]  # internal reasons with no approved code (never shown to customer)
    cap_multiple: Decimal | None
    cap_amount: Decimal | None
    cap_basis: str | None  # "CRD-003 thin-file" | "CRD-001 s.2 upper bound (income unknown)"
    requested_amount: Decimal | None
    unknown_inputs: list[str]
    suppress_sales: bool
    precedence_applied: list[str] = field(default_factory=list)
    eligible_from: date | None = None  # end of 6-month window when RECENT_INCREASE violated
    rules_version: str = ""

    def all_rules(self) -> list[RuleResult]:
        return self.mandatory + self.eligibility + ([self.thin_file] if self.thin_file else [])


def _parse_date(value: object) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


# ------------------------------------------------------------------------------------- KYC-008
@dataclass
class KycStatus:
    outcome: Outcome  # VIOLATED = overdue by more than the grace period
    band: str | None
    last_done: date | None
    refresh_years: int | None
    due_date: date | None
    overdue_days: int | None
    grace_days: int | None
    refs: list[PolicyRef]


def kyc_status(account: dict, today: date, params: PolicyParams) -> KycStatus:
    refs = [PolicyRef("POL-KYC-008", 4, 5), PolicyRef("POL-KYC-008", 7, 8)]
    band = account.get("kyc_risk_band")
    last = _parse_date(account.get("kyc_last_done"))
    try:
        years = int(params.value(f"kyc008.refresh_years_{band}")) if band in ("high", "medium", "low") else None
        grace = int(params.value("kyc008.overdue_grace_days"))
    except ParameterDrifted:
        years, grace = None, None
    if years is None or last is None or grace is None:
        return KycStatus(Outcome.UNKNOWN, band, last, years, None, None, grace, refs)
    due = add_years(last, years)
    overdue = (today - due).days
    outcome = Outcome.VIOLATED if overdue > grace else Outcome.SATISFIED  # "more than 90 days"
    return KycStatus(outcome, band, last, years, due, overdue, grace, refs)


# ------------------------------------------------------------------------------------- CRD-001 et al.
RECENT_INCREASE_RULE = "CRD001.S3.RECENT_INCREASE"


def _recent_increase(account: dict, today: date, params: PolicyParams,
                     months_key: str = "crd001.recent_increase_months") -> tuple[RuleResult, date | None]:
    refs = [PolicyRef("POL-CRD-001", 21, 21), PolicyRef("POL-CRD-011", 7, 9)]
    desc = "No limit increase approved in the preceding 6 months (CRD-001 s.3; prevails over CRD-011)"
    if "last_limit_increase_date" not in account:
        return RuleResult("CRD001.S3.RECENT_INCREASE", desc, Outcome.UNKNOWN, refs), None
    raw = account.get("last_limit_increase_date")
    try:
        months = int(params.value(months_key))
    except ParameterDrifted:
        return RuleResult("CRD001.S3.RECENT_INCREASE", desc, Outcome.UNKNOWN, refs, detail="parameter drift"), None
    if raw is None:  # field present and null: no increase on record
        return RuleResult("CRD001.S3.RECENT_INCREASE", desc, Outcome.SATISFIED, refs,
                          {"last_limit_increase_date": None}), None
    last = _parse_date(raw)
    if last is None:
        return RuleResult("CRD001.S3.RECENT_INCREASE", desc, Outcome.UNKNOWN, refs, detail="unparseable date"), None
    window_end = add_months(last, months)
    # Inclusive boundary (ASSUMPTIONS C): an increase exactly 6 calendar months ago still blocks.
    violated = today <= window_end
    return RuleResult("CRD001.S3.RECENT_INCREASE", desc, Outcome.VIOLATED if violated else Outcome.SATISFIED, refs,
                      {"last_limit_increase_date": last.isoformat(), "window_end": window_end.isoformat()},
                      internal_reason="RECENT_INCREASE" if violated else None), window_end


def _bool_check(account: dict, fld: str, rule_id: str, desc: str, refs: list[PolicyRef], reason: str) -> RuleResult:
    if fld not in account or not isinstance(account.get(fld), bool):
        return RuleResult(rule_id, desc, Outcome.UNKNOWN, refs)
    violated = account[fld] is True
    return RuleResult(rule_id, desc, Outcome.VIOLATED if violated else Outcome.SATISFIED, refs, {fld: account[fld]},
                      internal_reason=reason if violated else None)


def evaluate_limit_request(account: dict, today: date, params: PolicyParams, *,
                           requested_amount: Decimal | None = None,
                           missing_policies: list[str] | None = None,
                           unresolved_conflicts: list[dict] | None = None,
                           verified_precedence: list[str] | None = None) -> LimitDecision:
    """`verified_precedence`: ids of governance precedence rules whose source basis was verified for this
    corpus (None = not supplied, assume the configured PREC-001 is verified; the orchestrator always
    supplies it). Precedence is only *claimed* when verified."""
    def unavailable(why: str) -> LimitDecision:
        return LimitDecision(LimitOutcome.UNAVAILABLE, [], [], None, [], [], [], None, None, None,
                             requested_amount, [why], False, rules_version=params.rules_version)

    if missing_policies:
        return unavailable("mandatory policy unavailable: " + ", ".join(missing_policies))

    # --- mandatory declines (CRD-001 s.3, CON-004, SVC-005, KYC-008) -------------------------------
    vulnerable = _bool_check(account, "vulnerable_flag", "CON004.VULNERABLE",
                             "Customer not flagged vulnerable (CON-004; CRD-001 s.3)",
                             [PolicyRef("POL-CON-004", 9, 9), PolicyRef("POL-CRD-001", 19, 19)], "VULNERABLE_CUSTOMER")
    dispute = _bool_check(account, "open_dispute", "SVC005.OPEN_DISPUTE",
                          "No unresolved dispute on the account (CRD-001 s.3; SVC-005)",
                          [PolicyRef("POL-CRD-001", 20, 20), PolicyRef("POL-SVC-005", 8, 9)], "OPEN_DISPUTE")
    recent, window_end = _recent_increase(account, today, params)
    kyc = kyc_status(account, today, params)
    kyc_rule = RuleResult("KYC008.OVERDUE", "Re-KYC not overdue by more than 90 days (KYC-008)", kyc.outcome,
                          kyc.refs, {"kyc_last_done": kyc.last_done.isoformat() if kyc.last_done else None,
                                     "due_date": kyc.due_date.isoformat() if kyc.due_date else None,
                                     "overdue_days": kyc.overdue_days},
                          internal_reason="KYC_OVERDUE" if kyc.outcome == Outcome.VIOLATED else None)
    debt = RuleResult("CRD001.S3.DEBT_BURDEN", "Post-increase debt-burden ratio not above 55% (CRD-001 s.3)",
                      Outcome.UNKNOWN, [PolicyRef("POL-CRD-001", 18, 18)],
                      detail="income and existing obligations are not in the account record")
    mandatory = [vulnerable, dispute, recent, kyc_rule, debt]

    # --- eligibility (CRD-001 s.1) --------------------------------------------------------------------
    eligibility: list[RuleResult] = [
        RuleResult("CRD001.S1.STATEMENT_CYCLES", "Card open >= 6 statement cycles", Outcome.UNKNOWN,
                   [PolicyRef("POL-CRD-001", 6, 6)],
                   detail="no statement-cycle field; months_repayment_history is not treated as equivalent"),
        RuleResult("CRD001.S1.PAST_DUE", "No payment > 30 days past due in last 12 months", Outcome.UNKNOWN,
                   [PolicyRef("POL-CRD-001", 7, 7)], detail="no delinquency history in the account record"),
    ]
    util = account.get("avg_utilisation_3m")
    try:
        min_util = params.value("crd001.min_avg_utilisation")
        util_outcome = (Outcome.UNKNOWN if not isinstance(util, int | float) else
                        (Outcome.SATISFIED if Decimal(str(util)) >= min_util else Outcome.VIOLATED))
    except ParameterDrifted:
        util_outcome = Outcome.UNKNOWN
    eligibility.append(RuleResult("CRD001.S1.UTILISATION", "Average utilisation over last 3 cycles >= 40%",
                                  util_outcome, [PolicyRef("POL-CRD-001", 8, 8)], {"avg_utilisation_3m": util},
                                  internal_reason="UTILISATION_BELOW_THRESHOLD"
                                  if util_outcome == Outcome.VIOLATED else None))
    score = account.get("behavioural_score")
    try:
        min_score = params.value("crd001.min_behavioural_score")
        score_outcome = (Outcome.UNKNOWN if not isinstance(score, int | float) else
                         (Outcome.SATISFIED if Decimal(str(score)) >= min_score else Outcome.VIOLATED))
    except ParameterDrifted:
        score_outcome = Outcome.UNKNOWN
    eligibility.append(RuleResult("CRD001.S1.SCORE", "Internal behavioural score >= 620 (never disclosed)",
                                  score_outcome, [PolicyRef("POL-CRD-001", 9, 9)], {"behavioural_score": score},
                                  internal_reason="SCORE_BELOW_THRESHOLD"
                                  if score_outcome == Outcome.VIOLATED else None))

    # --- thin file (CRD-003 s.5): history < 6 months AND (no bureau record OR < 2 trade lines) -------------
    history = account.get("months_repayment_history")
    thin: RuleResult
    try:
        hist_limit = int(params.value("crd003.thin_file_history_months"))
        if not isinstance(history, int):
            thin = RuleResult("CRD003.THIN_FILE", "Thin-file status", Outcome.UNKNOWN, [PolicyRef("POL-CRD-003", 5, 6)])
        elif history >= hist_limit:
            thin = RuleResult("CRD003.THIN_FILE", "Thin-file status", Outcome.SATISFIED,
                              [PolicyRef("POL-CRD-003", 5, 6)], {"months_repayment_history": history},
                              detail="history criterion not met -> not thin-file")
        else:
            # History criterion met; bureau criterion cannot be evaluated (no bureau data) -> conditional.
            thin = RuleResult("CRD003.THIN_FILE", "Thin-file status", Outcome.VIOLATED,
                              [PolicyRef("POL-CRD-003", 5, 6)], {"months_repayment_history": history},
                              internal_reason="THIN_FILE",
                              detail="conditional: history < 6 months; bureau record unknown")
    except ParameterDrifted:
        thin = RuleResult("CRD003.THIN_FILE", "Thin-file status", Outcome.UNKNOWN, [PolicyRef("POL-CRD-003", 5, 6)])

    unknown_inputs = ["statement cycle count (CRD-001 s.1)", "payments more than 30 days past due (CRD-001 s.1)",
                      "assessed monthly net income (CRD-002)", "post-increase debt-burden ratio (CRD-001 s.3)"]
    if thin.outcome == Outcome.VIOLATED:
        unknown_inputs.append("bureau record / trade lines (CRD-003 s.5)")

    precedence = []
    if recent.outcome == Outcome.VIOLATED and (verified_precedence is None or "PREC-001" in verified_precedence):
        precedence.append("PREC-001: POL-CRD-001 s.3 (6 months) applied; POL-CRD-011 (3 months) superseded")

    violated = [r for r in mandatory if r.outcome == Outcome.VIOLATED]
    decline_reasons = [r.internal_reason for r in violated if r.internal_reason]
    codes = [c for c in (params.code_for(r) for r in decline_reasons) if c]
    unmapped = [r for r in decline_reasons if params.code_for(r) is None]
    current_limit = account.get("current_limit")
    limit_dec = Decimal(str(current_limit)) if isinstance(current_limit, int | float) else None

    def _param_or_none(key: str) -> Decimal | None:
        try:
            return params.value(key)
        except ParameterDrifted:
            return None

    # --- unresolved policy conflicts ------------------------------------------------------------------
    # A conflict only blocks a decision when it is *material* for this customer: for the known
    # recent-increase conflict (CRD-001 6 months vs CRD-011 3 months) both readings are evaluated and,
    # if they agree, the decision stands. Conflicts without an alternate evaluation are always material.
    material: list[dict] = []
    contested: set[str] = set()
    for conflict in unresolved_conflicts or []:
        if conflict.get("affects") == RECENT_INCREASE_RULE:
            alt, _ = _recent_increase(account, today, params, "crd011.superseded_interval_months")
            if recent.outcome != Outcome.UNKNOWN and alt.outcome == recent.outcome:
                continue
            contested.add(RECENT_INCREASE_RULE)
        else:
            contested.update(r.rule_id for r in mandatory)
        material.append(conflict)
    if material:
        precedence = []  # no precedence can be claimed while the conflict is unresolved
        uncontested = [r for r in violated if r.rule_id not in contested]
        decline_reasons = [r.internal_reason for r in uncontested if r.internal_reason]
        codes = [c for c in (params.code_for(r) for r in decline_reasons) if c]
        unmapped = [r for r in decline_reasons if params.code_for(r) is None]
        violated = uncontested

    cap_multiple = cap_amount = None
    cap_basis = None
    if violated:  # an uncontested mandatory decline applies whatever the conflict's outcome
        outcome = LimitOutcome.DECLINE
    elif material:
        outcome = LimitOutcome.REFER_CONFLICT
    elif thin.outcome == Outcome.VIOLATED:
        outcome = LimitOutcome.REFER_THIN_FILE
        cap_multiple, cap_basis = _param_or_none("crd003.thin_file_cap_multiple"), "CRD-003 thin-file cap"
    else:
        failed = [r for r in eligibility if r.outcome == Outcome.VIOLATED]
        outcome = LimitOutcome.REFER_REVIEW if failed else LimitOutcome.REFER_STANDARD
        unmapped += [r.internal_reason for r in failed if r.internal_reason]
        cap_multiple = _param_or_none("crd001.max_limit_multiple")
        cap_basis = "CRD-001 s.2 upper bound (income unknown)"
    if cap_multiple is not None and limit_dec is not None:
        cap_amount = (limit_dec * cap_multiple).quantize(Decimal("1"))

    return LimitDecision(
        outcome=outcome, mandatory=mandatory, eligibility=eligibility, thin_file=thin,
        decline_reasons=decline_reasons, reason_codes=codes, unmapped_reasons=unmapped,
        cap_multiple=cap_multiple, cap_amount=cap_amount, cap_basis=cap_basis, requested_amount=requested_amount,
        unknown_inputs=unknown_inputs, suppress_sales=vulnerable.outcome == Outcome.VIOLATED,
        precedence_applied=precedence,
        eligible_from=window_end if recent.outcome == Outcome.VIOLATED and RECENT_INCREASE_RULE not in contested
        else None,
        rules_version=params.rules_version,
    )


# ------------------------------------------------------------------------------------- FEE-007
@dataclass
class FeeWaiver:
    product: str | None
    threshold: Decimal | None
    spend: Decimal | None
    met: bool | None
    shortfall: Decimal | None
    param_key: str | None


def evaluate_fee_waiver(account: dict, params: PolicyParams) -> FeeWaiver:
    product = account.get("card_product")
    key = {"Classic": "fee007.waiver_threshold_classic", "Signature": "fee007.waiver_threshold_signature"}.get(product)
    spend_raw = account.get("card_year_spend")
    spend = Decimal(str(spend_raw)) if isinstance(spend_raw, int | float) else None
    try:
        threshold = params.value(key) if key else None
    except ParameterDrifted:
        threshold = None
    if threshold is None or spend is None:
        return FeeWaiver(product, threshold, spend, None, None, key)
    met = spend >= threshold  # "Waived on spend of X": reaching X qualifies
    return FeeWaiver(product, threshold, spend, met, None if met else threshold - spend, key)


def late_fee_for_balance(balance: Decimal, params: PolicyParams) -> Decimal:
    """'balance up to 10,000' is inclusive."""
    threshold = params.value("fee007.late_fee_balance_threshold")
    return params.value("fee007.late_fee_low") if balance <= threshold else params.value("fee007.late_fee_high")


def cash_advance_fee(amount: Decimal, params: PolicyParams) -> Decimal:
    pct = (amount * params.value("fee007.cash_advance_rate")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return max(pct, params.value("fee007.cash_advance_min"))


def forex_markup(amount: Decimal, params: PolicyParams) -> Decimal:
    return (amount * params.value("fee007.forex_markup")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
