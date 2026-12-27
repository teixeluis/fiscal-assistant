"""Core payroll cycle, category classification, and equitable distribution logic."""

from __future__ import annotations

from datetime import date, timedelta
import re
from typing import Optional

from fiscal_assistant.config import AppConfig, CategoriesConfig
from fiscal_assistant.irs import compute_irs_headroom
from fiscal_assistant.models import (
    CoverflexSnapshot,
    EquitablePlan,
    FiscalEstimate,
    PayrollCycle,
)


def resolve_payroll_cycle(ref_date: date, cutoff_day: int) -> PayrollCycle:
    """Determine the active payroll cycle and days remaining until submission cutoff.

    If `ref_date.day <= cutoff_day`, expenses submitted now count for the current
    month's salary (cutoff is `cutoff_day` of the current month).
    Otherwise, the current month's cutoff has passed and new expenses count for
    next month's salary.
    """
    if ref_date.day <= cutoff_day:
        year, month = ref_date.year, ref_date.month
    else:
        if ref_date.month == 12:
            year, month = ref_date.year + 1, 1
        else:
            year, month = ref_date.year, ref_date.month + 1

    prev_year, prev_month = (year - 1, 12) if month == 1 else (year, month - 1)
    previous_cutoff = date(prev_year, prev_month, cutoff_day)
    window_start = previous_cutoff + timedelta(days=1)

    cutoff_date = date(year, month, cutoff_day)
    days_remaining = (cutoff_date - ref_date).days
    return PayrollCycle(
        salary_year=year,
        salary_month=month,
        window_start=window_start,
        cutoff_date=cutoff_date,
        days_remaining=days_remaining,
    )


def months_until_next_bonus(salary_month: int, bonus_months: list[int]) -> int:
    """Calculate how many payroll months remain until the next bonus deposit."""
    distances = [((bm - salary_month) % 12) or 12 for bm in bonus_months]
    return min(distances)


def _normalize_category_text(value: str) -> str:
    """Normalize category names/slugs (e.g. 'internet_at_home_34854245' -> 'internet at home')."""
    norm = value.strip().lower().replace("_", " ").replace("-", " ")
    norm = re.sub(r"\s+\d{4,}$", "", norm)
    return re.sub(r"\s+", " ", norm).strip()


def is_category_taxable(category: str, cfg: CategoriesConfig) -> bool:
    """Determine whether an expense category counts toward taxable IRS income."""
    norm = _normalize_category_text(category)
    if not norm:
        return cfg.default_taxable

    exempt = [_normalize_category_text(k) for k in cfg.exempt if k]
    taxable = [_normalize_category_text(k) for k in cfg.taxable if k]

    if norm in exempt:
        return False
    if norm in taxable:
        return True

    for kw in exempt:
        if kw in norm:
            return False
    for kw in taxable:
        if kw in norm:
            return True

    return cfg.default_taxable


def estimate_fiscal_allowance(
    snapshot: CoverflexSnapshot,
    cfg: AppConfig,
    reference_date: Optional[date] = None,
) -> FiscalEstimate:
    """Calculate how much can still be submitted before cutoff without jumping IRS bracket."""
    ref_date = reference_date or date.today()
    cycle = resolve_payroll_cycle(ref_date, cfg.schedule.submission_cutoff_day)

    submitted_taxable = 0.0
    submitted_exempt = 0.0
    for item in snapshot.submitted_expenses:
        if item.submitted_date is not None and not (cycle.window_start <= item.submitted_date <= cycle.cutoff_date):
            continue
        if is_category_taxable(item.category, cfg.categories):
            submitted_taxable += item.amount
        else:
            submitted_exempt += item.amount

    submitted_taxable = max(0.0, round(submitted_taxable, 2))
    submitted_exempt = max(0.0, round(submitted_exempt, 2))
    submitted_total = round(submitted_taxable + submitted_exempt, 2)

    irs_headroom = compute_irs_headroom(cfg.irs, submitted_taxable)

    months_left = months_until_next_bonus(cycle.salary_month, cfg.schedule.bonus_months)
    total_pool = snapshot.balance + submitted_total
    monthly_target = round(total_pool / months_left, 2) if months_left > 0 else round(total_pool, 2)
    remaining_equitable = max(0.0, round(monthly_target - submitted_total, 2))

    equitable_plan = EquitablePlan(
        months_until_next_bonus=months_left,
        monthly_target=monthly_target,
        already_submitted_total=submitted_total,
        remaining_equitable_allowance=remaining_equitable,
    )

    # Total submittable (if exempt) is bounded by available balance and equitable target
    recommended_total = max(0.0, round(min(snapshot.balance, remaining_equitable), 2))

    # Taxable submittable is additionally bounded by remaining IRS bracket headroom
    if irs_headroom.remaining_fiscal_headroom is not None:
        recommended_taxable = max(
            0.0,
            round(min(recommended_total, irs_headroom.remaining_fiscal_headroom), 2),
        )
    else:
        recommended_taxable = recommended_total

    warnings: list[str] = []
    if irs_headroom.exceeded_bracket:
        warnings.append(
            f"ATENÇÃO: O rendimento tributável ({irs_headroom.base_taxable_salary + submitted_taxable:.2f} €) "
            f"já ultrapassou o teto do escalão ({irs_headroom.bracket_ceiling:.2f} €)."
        )
    elif (
        irs_headroom.remaining_fiscal_headroom is not None
        and irs_headroom.remaining_fiscal_headroom < remaining_equitable
    ):
        warnings.append(
            f"O limite fiscal de IRS ({irs_headroom.remaining_fiscal_headroom:.2f} €) é inferior "
            f"ao objetivo mensal equitativo ({remaining_equitable:.2f} €). "
            "Prioriza despesas isentas de IRS para o restante."
        )

    return FiscalEstimate(
        reference_date=ref_date,
        cycle=cycle,
        balance=round(snapshot.balance, 2),
        already_submitted_taxable=submitted_taxable,
        already_submitted_exempt=submitted_exempt,
        irs_headroom=irs_headroom,
        equitable_plan=equitable_plan,
        recommended_remaining_taxable=recommended_taxable,
        recommended_remaining_total=recommended_total,
        source=snapshot.source,
        warnings=warnings,
    )
