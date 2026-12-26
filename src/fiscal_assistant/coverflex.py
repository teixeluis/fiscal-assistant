"""Coverflex client protocol, errors, currency parser, and manual fallback."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Protocol
import re

from fiscal_assistant.models import CoverflexSnapshot, ExpenseItem


class CoverflexError(RuntimeError):
    """Base error for Coverflex integration."""


class SessionExpiredError(CoverflexError):
    """Raised when Coverflex session is missing or expired."""


class CoverflexScrapeError(CoverflexError):
    """Raised when Coverflex API response cannot be parsed or fails."""


class CoverflexClient(Protocol):
    """Protocol for retrieving Coverflex balance and submitted expenses."""

    def fetch_snapshot(self, non_interactive: bool = False) -> CoverflexSnapshot: ...


def parse_euro_amount(text: str) -> Optional[float]:
    """Parse European or US formatted currency strings like '1.234,56 €' or '250.00'."""
    cleaned = re.sub(r"[^\d,.\-]", "", text.strip())
    if not cleaned:
        return None

    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        parts = cleaned.split(",")
        if len(parts[-1]) <= 2:
            cleaned = cleaned.replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")

    try:
        return round(float(cleaned), 2)
    except ValueError:
        return None


@dataclass
class ManualCoverflexClient:
    """Manual/CLI fallback client for testing or offline estimation."""

    balance: float
    submitted_expenses: list[ExpenseItem]

    def fetch_snapshot(self, non_interactive: bool = False) -> CoverflexSnapshot:
        return CoverflexSnapshot(
            balance=self.balance,
            submitted_expenses=self.submitted_expenses,
            source="manual",
        )
