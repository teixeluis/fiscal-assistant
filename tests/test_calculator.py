"""Tests for payroll cycle resolution, category taxability, and equitable distribution."""

from datetime import date

from fiscal_assistant.calculator import (
    estimate_fiscal_allowance,
    is_category_taxable,
    months_until_next_bonus,
    resolve_payroll_cycle,
)
from fiscal_assistant.config import AppConfig, CategoriesConfig, IrsConfig, ScheduleConfig
from fiscal_assistant.models import CoverflexSnapshot, ExpenseItem, IrsBracket


def test_resolve_payroll_cycle_before_and_after_cutoff():
    c1 = resolve_payroll_cycle(date(2026, 12, 5), cutoff_day=10)
    assert c1.label == "2026-12"
    assert c1.window_start == date(2026, 11, 11)
    assert c1.cutoff_date == date(2026, 12, 10)
    assert c1.days_remaining == 5

    c2 = resolve_payroll_cycle(date(2026, 12, 10), cutoff_day=10)
    assert c2.label == "2026-12"
    assert c2.window_start == date(2026, 11, 11)
    assert c2.days_remaining == 0

    c3 = resolve_payroll_cycle(date(2026, 12, 26), cutoff_day=10)
    assert c3.label == "2027-01"
    assert c3.window_start == date(2026, 12, 11)
    assert c3.cutoff_date == date(2027, 1, 10)
    assert c3.days_remaining == 15


def test_months_until_next_bonus_quarterly():
    bonus_months = [1, 4, 7, 10]
    assert months_until_next_bonus(1, bonus_months) == 3
    assert months_until_next_bonus(2, bonus_months) == 2
    assert months_until_next_bonus(3, bonus_months) == 1
    assert months_until_next_bonus(12, bonus_months) == 1


def test_category_taxability():
    cat_cfg = CategoriesConfig(
        taxable=["telecom", "technology"],
        exempt=["transport", "health"],
        default_taxable=True,
    )
    assert is_category_taxable("Telecomunicações - Internet", cat_cfg) is True
    assert is_category_taxable("Transportes Públicos", cat_cfg) is False
    assert is_category_taxable("Health Insurance", cat_cfg) is False
    assert is_category_taxable("Desconhecida", cat_cfg) is True


def test_estimate_bounded_by_irs_headroom():
    cfg = AppConfig(
        irs=IrsConfig(
            base_taxable_salary=1950.0,
            safety_margin_eur=0.01,
            brackets=[IrsBracket(up_to=2078.0, rate=0.32, name="E7")],
        ),
        schedule=ScheduleConfig(submission_cutoff_day=10, bonus_months=[1, 4, 7, 10]),
    )
    # Cycle 2027-01 -> 3 months until April bonus. Balance 900 -> 300/month equitable target.
    # Fiscal headroom is 127.99 EUR - 50 EUR = 77.99 EUR.
    snapshot = CoverflexSnapshot(
        balance=850.0,
        submitted_expenses=[
            ExpenseItem(amount=50.0, category="telecom"),
        ],
    )
    est = estimate_fiscal_allowance(snapshot, cfg, reference_date=date(2026, 12, 26))
    assert est.cycle.label == "2027-01"
    assert est.equitable_plan.months_until_next_bonus == 3
    assert est.equitable_plan.monthly_target == 300.0
    assert est.equitable_plan.remaining_equitable_allowance == 250.0
    assert est.recommended_remaining_total == 250.0
    assert est.recommended_remaining_taxable == 77.99
    assert len(est.warnings) == 1


def test_estimate_bounded_by_equitable_target():
    cfg = AppConfig(
        irs=IrsConfig(
            base_taxable_salary=1500.0,
            safety_margin_eur=0.01,
            brackets=[IrsBracket(up_to=2078.0, rate=0.32, name="E7")],
        ),
        schedule=ScheduleConfig(submission_cutoff_day=10, bonus_months=[1, 4, 7, 10]),
    )
    # Cycle 2027-02 -> 2 months until April bonus. Balance 300 -> 150/month.
    snapshot = CoverflexSnapshot(balance=300.0, submitted_expenses=[])
    est = estimate_fiscal_allowance(snapshot, cfg, reference_date=date(2027, 2, 5))
    assert est.cycle.label == "2027-02"
    assert est.equitable_plan.months_until_next_bonus == 2
    assert est.recommended_remaining_taxable == 150.0
    assert est.recommended_remaining_total == 150.0
    assert est.warnings == []


def test_estimate_filters_expenses_outside_cutoff_window():
    cfg = AppConfig(
        irs=IrsConfig(
            base_taxable_salary=1500.0,
            safety_margin_eur=0.01,
            brackets=[IrsBracket(up_to=2078.0, rate=0.32, name="E7")],
        ),
        schedule=ScheduleConfig(submission_cutoff_day=10, bonus_months=[1, 4, 7, 10]),
    )
    # Active cycle on 2026-12-27 is 2027-01: window_start=2026-12-11, cutoff=2027-01-10
    snapshot = CoverflexSnapshot(
        balance=500.0,
        submitted_expenses=[
            ExpenseItem(amount=100.0, category="telecom", submitted_date=date(2026, 12, 10)),  # previous cycle
            ExpenseItem(amount=40.0, category="telecom", submitted_date=date(2026, 12, 11)),   # included
            ExpenseItem(amount=60.0, category="transport", submitted_date=date(2026, 12, 20)), # included (exempt)
        ],
    )
    est = estimate_fiscal_allowance(snapshot, cfg, reference_date=date(2026, 12, 27))
    assert est.already_submitted_taxable == 40.0
    assert est.already_submitted_exempt == 60.0
    assert est.equitable_plan.already_submitted_total == 100.0


def test_category_taxability_coverflex_english_slugs():
    cfg = CategoriesConfig()
    assert is_category_taxable("education_training", cfg) is False
    assert is_category_taxable("health_wellbeing", cfg) is False
    assert is_category_taxable("transportation", cfg) is False
    assert is_category_taxable("internet_at_home_34854245", cfg) is True
    assert is_category_taxable("technology", cfg) is True
    assert is_category_taxable("bike_34854245", cfg) is True  # unknown -> conservative default


def test_estimate_nets_refunds_within_cycle_and_clamps_negative_totals():
    cfg = AppConfig(
        irs=IrsConfig(base_taxable_salary=1500.0),
        schedule=ScheduleConfig(submission_cutoff_day=5, bonus_months=[2, 5, 8, 11]),
    )
    snapshot = CoverflexSnapshot(
        balance=35.85,
        submitted_expenses=[
            ExpenseItem(amount=35.85, category="education_training", submitted_date=date(2026, 12, 6)),
            ExpenseItem(amount=100.0, category="technology", submitted_date=date(2026, 12, 10)),
            ExpenseItem(amount=-35.85, category="education_training", submitted_date=date(2026, 12, 22)),
            ExpenseItem(amount=-500.0, category="technology", submitted_date=date(2026, 12, 23)),
        ],
    )
    est = estimate_fiscal_allowance(snapshot, cfg, reference_date=date(2026, 12, 27))
    assert est.already_submitted_taxable == 0.0
    assert est.already_submitted_exempt == 0.0
    assert est.equitable_plan.already_submitted_total == 0.0
    assert est.equitable_plan.monthly_target == 35.85
