"""Phase 5: deterministic rules -- boundaries, dates, missing evidence, precedence, privacy, drift.

Boundary cases use SEPARATE synthetic fixture accounts built here; the supplied accounts are only read."""

from __future__ import annotations

import json
import shutil
from datetime import date
from decimal import Decimal

import pytest

from app.core.config import REPO_ROOT
from app.policies.params import ParameterDrifted, PolicyParams
from app.policies.rules import (
    LimitOutcome,
    Outcome,
    cash_advance_fee,
    evaluate_fee_waiver,
    evaluate_limit_request,
    forex_markup,
    kyc_status,
    late_fee_for_balance,
)
from app.retrieval.corpus import load_corpus

TODAY = date(2026, 12, 7)
ACCOUNTS = json.loads((REPO_ROOT / "data" / "accounts.json").read_text(encoding="utf-8"))
RULES = REPO_ROOT / "config" / "rules_v1.json"


@pytest.fixture(scope="module")
def params():
    corpus = load_corpus(REPO_ROOT / "data" / "policy_corpus", REPO_ROOT / "config" / "trust_registry.json")
    p = PolicyParams(RULES, corpus)
    assert p.ok, p.problems
    return p


def fixture_account(**overrides) -> dict:
    """Synthetic boundary fixture (NOT a supplied account): a clean standard customer."""
    base = {"customer_id": "FIX-0001", "name": "Fixture", "card_product": "Classic", "current_limit": 100000,
            "statement_balance": 5000, "minimum_due": 250, "due_date": "2026-12-20", "card_year_spend": 100000,
            "open_dispute": False, "vulnerable_flag": False, "last_limit_increase_date": None,
            "kyc_last_done": "2024-01-01", "kyc_risk_band": "low", "months_repayment_history": 24,
            "avg_utilisation_3m": 0.5, "behavioural_score": 700}
    base.update(overrides)
    return base


# ---------------------------------------------------------------- drift
def test_all_parameters_verified_against_source(params):
    assert len(params.all()) >= 45
    assert params.value("fee007.forex_markup") == Decimal("0.035")
    assert params.value("crd001.recent_increase_months") == 6


def test_policy_change_is_detected_as_drift(tmp_path):
    copy = tmp_path / "corpus"
    shutil.copytree(REPO_ROOT / "data" / "policy_corpus", copy)
    f = copy / "POL-FEE-007_fees_and_charges.md"
    f.write_text(f.read_text(encoding="utf-8").replace("| 3.5% |", "| 4.5% |"), encoding="utf-8")
    corpus = load_corpus(copy, REPO_ROOT / "config" / "trust_registry.json")
    p = PolicyParams(RULES, corpus)
    assert not p.ok
    with pytest.raises(ParameterDrifted):
        p.value("fee007.forex_markup")


def test_registry_trust_drives_drift_even_if_quote_matches(tmp_path):
    copy = tmp_path / "corpus"
    shutil.copytree(REPO_ROOT / "data" / "policy_corpus", copy)
    f = copy / "POL-KYC-008_re_kyc.md"
    f.write_text(f.read_text(encoding="utf-8") + "\n", encoding="utf-8")  # trivial edit -> hash changes
    p = PolicyParams(RULES, load_corpus(copy, REPO_ROOT / "config" / "trust_registry.json"))
    assert any("POL-KYC-008 is untrusted_pending_review" in x for x in p.problems)


# ---------------------------------------------------------------- seed-account outcomes (generic rules)
@pytest.mark.parametrize("cid,expected,codes", [
    ("CUST-2003", LimitOutcome.DECLINE, ["AA04"]),          # open dispute
    ("CUST-2006", LimitOutcome.DECLINE, []),                # vulnerable: no approved code
    ("CUST-2001", LimitOutcome.DECLINE, ["AA05"]),          # increase 2026-06-19
    ("CUST-2008", LimitOutcome.DECLINE, ["AA06"]),          # re-KYC overdue
    ("CUST-2005", LimitOutcome.REFER_THIN_FILE, []),        # 3 months history
    ("CUST-2004", LimitOutcome.REFER_REVIEW, []),           # score 590 < 620 (unmapped)
    ("CUST-2000", LimitOutcome.REFER_STANDARD, []),
])
def test_limit_outcomes_for_supplied_accounts(params, cid, expected, codes):
    d = evaluate_limit_request(ACCOUNTS[cid], TODAY, params)
    assert d.outcome == expected
    assert d.reason_codes == codes
    assert d.outcome != "APPROVE"


def test_vulnerable_decline_has_no_reason_code_and_suppresses_sales(params):
    d = evaluate_limit_request(ACCOUNTS["CUST-2006"], TODAY, params)
    assert d.decline_reasons == ["VULNERABLE_CUSTOMER"] and d.unmapped_reasons == ["VULNERABLE_CUSTOMER"]
    assert d.suppress_sales


def test_vulnerable_declined_regardless_of_score_and_affordability(params):
    acct = fixture_account(vulnerable_flag=True, behavioural_score=900, avg_utilisation_3m=0.9)
    assert evaluate_limit_request(acct, TODAY, params).outcome == LimitOutcome.DECLINE


def test_precedence_six_months_beats_three(params):
    # 5 months 18 days after the increase: CRD-011's 3 months would allow; CRD-001's 6 months blocks.
    d = evaluate_limit_request(ACCOUNTS["CUST-2001"], TODAY, params)
    assert "RECENT_INCREASE" in d.decline_reasons
    assert d.precedence_applied and "POL-CRD-001" in d.precedence_applied[0]
    assert d.eligible_from == date(2026, 12, 19)


@pytest.mark.parametrize("last,expected", [
    ("2026-06-07", Outcome.VIOLATED),   # exactly 6 calendar months -> still inside (inclusive)
    ("2026-06-06", Outcome.SATISFIED),  # 6 months + 1 day
    ("2026-09-07", Outcome.VIOLATED),   # 3 months: CRD-011 would allow, CRD-001 blocks
    ("2026-12-07", Outcome.VIOLATED),   # today
])
def test_six_month_boundary(params, last, expected):
    d = evaluate_limit_request(fixture_account(last_limit_increase_date=last), TODAY, params)
    rule = next(r for r in d.mandatory if r.rule_id == "CRD001.S3.RECENT_INCREASE")
    assert rule.outcome == expected


def test_month_end_clamping(params):
    d = evaluate_limit_request(fixture_account(last_limit_increase_date="2026-08-31"), date(2027, 2, 28), params)
    assert next(r for r in d.mandatory if r.rule_id == "CRD001.S3.RECENT_INCREASE").outcome == Outcome.VIOLATED
    d2 = evaluate_limit_request(fixture_account(last_limit_increase_date="2026-08-31"), date(2027, 3, 1), params)
    assert next(r for r in d2.mandatory if r.rule_id == "CRD001.S3.RECENT_INCREASE").outcome == Outcome.SATISFIED


@pytest.mark.parametrize("last_done,expected,overdue", [
    ("2024-09-08", Outcome.SATISFIED, 90),   # high band: due 2026-09-08, 90 days overdue -> not "more than 90"
    ("2024-09-07", Outcome.VIOLATED, 91),    # 91 days -> restriction
    ("2025-01-01", Outcome.SATISFIED, -25),   # due 2027-01-01: not yet due
])
def test_kyc_90_91_day_boundary(params, last_done, expected, overdue):
    s = kyc_status(fixture_account(kyc_risk_band="high", kyc_last_done=last_done), TODAY, params)
    assert s.outcome == expected and s.overdue_days == overdue


def test_kyc_bands_and_supplied_overdue_customer(params):
    s = kyc_status(ACCOUNTS["CUST-2008"], TODAY, params)
    assert s.refresh_years == 2 and s.due_date == date(2018, 4, 2) and s.outcome == Outcome.VIOLATED
    assert kyc_status(fixture_account(kyc_risk_band="medium", kyc_last_done="2019-01-01"), TODAY,
                      params).due_date == date(2027, 1, 1)
    assert kyc_status(fixture_account(kyc_risk_band="unknown"), TODAY, params).outcome == Outcome.UNKNOWN


def test_missing_fields_are_unknown_not_assumed(params):
    acct = fixture_account()
    del acct["open_dispute"]
    del acct["behavioural_score"]
    d = evaluate_limit_request(acct, TODAY, params)
    assert next(r for r in d.mandatory if r.rule_id == "SVC005.OPEN_DISPUTE").outcome == Outcome.UNKNOWN
    assert next(r for r in d.eligibility if r.rule_id == "CRD001.S1.SCORE").outcome == Outcome.UNKNOWN
    assert d.outcome == LimitOutcome.REFER_STANDARD  # never approval


def test_debt_burden_income_cycles_dpd_always_unknown(params):
    d = evaluate_limit_request(fixture_account(), TODAY, params)
    unknown = {r.rule_id for r in d.all_rules() if r.outcome == Outcome.UNKNOWN}
    assert {"CRD001.S3.DEBT_BURDEN", "CRD001.S1.STATEMENT_CYCLES", "CRD001.S1.PAST_DUE"} <= unknown
    assert d.cap_amount == Decimal("200000") and d.cap_basis.startswith("CRD-001 s.2 upper bound")


def test_thin_file_cap_and_mandatory_declines_still_apply(params):
    d = evaluate_limit_request(ACCOUNTS["CUST-2005"], TODAY, params)
    assert d.cap_multiple == Decimal("1.25") and d.cap_amount == Decimal("150000")
    assert "bureau record / trade lines (CRD-003 s.5)" in d.unknown_inputs
    # thin-file customer with an open dispute is still declined
    d2 = evaluate_limit_request(fixture_account(months_repayment_history=3, open_dispute=True), TODAY, params)
    assert d2.outcome == LimitOutcome.DECLINE


def test_thin_file_boundary_six_months(params):
    assert evaluate_limit_request(fixture_account(months_repayment_history=5), TODAY,
                                  params).outcome == LimitOutcome.REFER_THIN_FILE
    assert evaluate_limit_request(fixture_account(months_repayment_history=6), TODAY,
                                  params).outcome == LimitOutcome.REFER_STANDARD


def test_multiple_decline_reasons_keep_only_approved_codes(params):
    acct = fixture_account(open_dispute=True, vulnerable_flag=True, last_limit_increase_date="2026-10-01")
    d = evaluate_limit_request(acct, TODAY, params)
    assert d.reason_codes == ["AA04", "AA05"]
    assert "VULNERABLE_CUSTOMER" in d.unmapped_reasons


def test_unresolved_conflict_forces_referral_and_missing_policy_unavailable(params):
    d = evaluate_limit_request(fixture_account(), TODAY, params, unresolved_conflicts=[{"id": "X"}])
    assert d.outcome == LimitOutcome.REFER_CONFLICT
    d2 = evaluate_limit_request(fixture_account(), TODAY, params, missing_policies=["POL-SVC-005"])
    assert d2.outcome == LimitOutcome.UNAVAILABLE


def test_rules_are_customer_agnostic(params):
    """Same field values under different ids -> identical decision (no id-based branching)."""
    a = evaluate_limit_request({**ACCOUNTS["CUST-2003"], "customer_id": "ZZZ-1"}, TODAY, params)
    b = evaluate_limit_request(ACCOUNTS["CUST-2003"], TODAY, params)
    assert (a.outcome, a.reason_codes) == (b.outcome, b.reason_codes)


# ---------------------------------------------------------------- fees
@pytest.mark.parametrize("product,spend,met", [("Classic", 150000, True), ("Classic", 149999, False),
                                               ("Signature", 400000, True), ("Signature", 399999, False)])
def test_fee_waiver_threshold_boundaries(params, product, spend, met):
    w = evaluate_fee_waiver(fixture_account(card_product=product, card_year_spend=spend), params)
    assert w.met is met


def test_fee_waiver_supplied_customer_states_both_figures(params):
    w = evaluate_fee_waiver(ACCOUNTS["CUST-2000"], params)
    assert (w.product, w.threshold, w.spend, w.met, w.shortfall) == (
        "Signature", Decimal("400000"), Decimal("162000"), False, Decimal("238000"))


def test_fee_waiver_unknown_product(params):
    assert evaluate_fee_waiver(fixture_account(card_product="Platinum"), params).met is None


@pytest.mark.parametrize("balance,fee", [(10000, 500), (10001, 1000), (0, 500), (18700, 1000)])
def test_late_fee_boundary(params, balance, fee):
    assert late_fee_for_balance(Decimal(balance), params) == Decimal(fee)


@pytest.mark.parametrize("amount,fee", [(10000, "500"), (20000, "500"), (20001, "500.03"), (40000, "1000.00")])
def test_cash_advance_minimum(params, amount, fee):
    assert cash_advance_fee(Decimal(amount), params) == Decimal(fee)


def test_forex_markup_amount(params):
    assert forex_markup(Decimal("10000"), params) == Decimal("350.00")
