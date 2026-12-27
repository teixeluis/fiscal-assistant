"""Data models for fiscal-assistant."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional


@dataclass(frozen=True)
class ExpenseItem:
    """Represents a Coverflex expense or reimbursement request."""

    amount: float  # negative for refunds that offset an expense
    category: str
    description: str = ""
    submitted_date: Optional[date] = None
    status: str = "submitted"


@dataclass(frozen=True)
class CoverflexSnapshot:
    """Data retrieved from Coverflex (or provided manually)."""

    balance: float
    submitted_expenses: list[ExpenseItem] = field(default_factory=list)
    source: str = "coverflex"


@dataclass(frozen=True)
class PayrollCycle:
    """Active payroll submission window."""

    salary_year: int
    salary_month: int
    window_start: date
    cutoff_date: date
    days_remaining: int

    @property
    def label(self) -> str:
        return f"{self.salary_year:04d}-{self.salary_month:02d}"


@dataclass(frozen=True)
class IrsBracket:
    """Single Portuguese IRS withholding bracket."""

    up_to: Optional[float]  # None means no upper limit (top bracket)
    rate: float  # Marginal withholding rate (e.g. 0.22 for 22%)
    parcela_abater: float = 0.0
    name: str = ""


@dataclass(frozen=True)
class IrsHeadroom:
    """Result of evaluating base salary + taxable reimbursements against IRS brackets."""

    base_taxable_salary: float
    current_bracket: IrsBracket
    next_bracket: Optional[IrsBracket]
    bracket_ceiling: Optional[float]
    max_taxable_reimbursement: Optional[float]
    already_submitted_taxable: float
    remaining_fiscal_headroom: Optional[float]
    exceeded_bracket: bool


@dataclass(frozen=True)
class EquitablePlan:
    """Equitable monthly distribution calculation."""

    months_until_next_bonus: int
    monthly_target: float
    already_submitted_total: float
    remaining_equitable_allowance: float


@dataclass(frozen=True)
class FiscalEstimate:
    """Complete daily/manual estimation result."""

    reference_date: date
    cycle: PayrollCycle
    balance: float
    already_submitted_taxable: float
    already_submitted_exempt: float
    irs_headroom: IrsHeadroom
    equitable_plan: EquitablePlan
    recommended_remaining_taxable: float
    recommended_remaining_total: float
    source: str = "coverflex"
    warnings: list[str] = field(default_factory=list)
