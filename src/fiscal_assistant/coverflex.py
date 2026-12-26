"""Coverflex clients (Playwright with persistent session + 2FA SMS, and manual fallback)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Optional, Protocol
import getpass
import re

from fiscal_assistant.config import CoverflexConfig
from fiscal_assistant.models import CoverflexSnapshot, ExpenseItem


class CoverflexError(RuntimeError):
    """Base error for Coverflex integration."""


class SessionExpiredError(CoverflexError):
    """Raised when Coverflex requires interactive login/2FA in non-interactive mode."""


class CoverflexScrapeError(CoverflexError):
    """Raised when expected Coverflex page elements cannot be parsed."""


class CoverflexClient(Protocol):
    """Protocol for retrieving Coverflex balance and submitted expenses."""

    def fetch_snapshot(self, non_interactive: bool = False) -> CoverflexSnapshot: ...


def parse_euro_amount(text: str) -> Optional[float]:
    """Parse European or US formatted currency strings like '1.234,56 €' or '250.00'."""
    cleaned = re.sub(r"[^\d,.\-]", "", text.strip())
    if not cleaned:
        return None

    # If both ',' and '.' are present, the last separator is the decimal separator.
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        # Assume comma is decimal separator when followed by 1-2 digits, else thousands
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


class PlaywrightCoverflexClient:
    """Scrapes Coverflex using a persistent Playwright browser profile for 2FA reuse."""

    def __init__(
        self,
        cfg: CoverflexConfig,
        prompt_fn: Optional[Callable[[str, bool], str]] = None,
        debug_html_path: Optional[Path] = None,
    ) -> None:
        self.cfg = cfg
        self._prompt_fn = prompt_fn or self._default_prompt
        self._debug_html_path = debug_html_path

    @staticmethod
    def _default_prompt(message: str, secret: bool = False) -> str:
        if secret:
            return getpass.getpass(f"{message}: ")
        return input(f"{message}: ").strip()

    def _ensure_playwright(self):
        try:
            from playwright.sync_api import sync_playwright  # type: ignore
        except ImportError as exc:
            raise CoverflexScrapeError(
                "Playwright não está instalado. Instala com: pip install playwright && playwright install chromium"
            ) from exc
        return sync_playwright

    def login_interactive(self) -> None:
        """Open Coverflex, perform login + SMS 2FA if needed, and persist the session."""
        sync_playwright = self._ensure_playwright()
        self.cfg.session_dir.mkdir(parents=True, exist_ok=True)

        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(self.cfg.session_dir),
                headless=self.cfg.headless,
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.set_default_timeout(self.cfg.timeout_ms)
                page.goto(self.cfg.url, wait_until="domcontentloaded")
                self._handle_auth_if_needed(page, non_interactive=False)
            finally:
                context.close()

    def fetch_snapshot(self, non_interactive: bool = False) -> CoverflexSnapshot:
        """Fetch current Coverflex balance and submitted/pending reimbursement items."""
        sync_playwright = self._ensure_playwright()
        self.cfg.session_dir.mkdir(parents=True, exist_ok=True)

        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(self.cfg.session_dir),
                headless=self.cfg.headless,
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.set_default_timeout(self.cfg.timeout_ms)
                page.goto(self.cfg.url, wait_until="networkidle")

                self._handle_auth_if_needed(page, non_interactive=non_interactive)

                if self._debug_html_path is not None:
                    self._debug_html_path.write_text(page.content(), encoding="utf-8")

                balance = self._extract_balance(page)
                expenses = self._extract_submitted_expenses(page)
                return CoverflexSnapshot(
                    balance=balance,
                    submitted_expenses=expenses,
                    source="coverflex",
                )
            finally:
                context.close()

    def _is_login_page(self, page) -> bool:
        pwd_sel = self.cfg.selectors["password_input"]
        otp_sel = self.cfg.selectors["otp_input"]
        return (
            "login" in page.url.lower()
            or "auth" in page.url.lower()
            or page.locator(pwd_sel).count() > 0
            or page.locator(otp_sel).count() > 0
        )

    def _handle_auth_if_needed(self, page, non_interactive: bool) -> None:
        if not self._is_login_page(page):
            return

        if non_interactive:
            raise SessionExpiredError(
                "Sessão Coverflex expirada ou 2FA necessário. "
                "Executa 'fiscal-assistant login' manualmente para autenticar."
            )

        user_sel = self.cfg.selectors["username_input"]
        pwd_sel = self.cfg.selectors["password_input"]
        submit_sel = self.cfg.selectors["submit_button"]
        otp_sel = self.cfg.selectors["otp_input"]

        if page.locator(user_sel).count() > 0:
            username = self.cfg.username or self._prompt_fn("Coverflex username/email", False)
            page.locator(user_sel).first.fill(username)

        if page.locator(pwd_sel).count() > 0:
            password = self.cfg.password or self._prompt_fn("Coverflex password", True)
            page.locator(pwd_sel).first.fill(password)

        if page.locator(submit_sel).count() > 0 and page.locator(otp_sel).count() == 0:
            page.locator(submit_sel).first.click()
            page.wait_for_timeout(2000)

        # Handle SMS 2FA prompt if present
        otp_count = page.locator(otp_sel).count()
        if otp_count > 0:
            otp_code = self._prompt_fn("Código SMS 2FA Coverflex", False).strip()
            self._fill_otp(page, otp_sel, otp_code)
            if page.locator(submit_sel).count() > 0:
                page.locator(submit_sel).first.click()
            else:
                page.locator(otp_sel).nth(otp_count - 1).press("Enter")

        # Wait for SPA redirect / auth completion (up to 15s)
        self._wait_until_authenticated(page)
        if self._is_login_page(page):
            if self._debug_html_path is not None:
                self._debug_html_path.write_text(page.content(), encoding="utf-8")
            raise CoverflexScrapeError(
                f"Autenticação Coverflex não concluída (URL atual: {page.url}). "
                "Verifica credenciais, código SMS ou corre com '--headed --save-debug-html debug.html' para inspecionar."
            )

    @staticmethod
    def _fill_otp(page, otp_sel: str, otp_code: str) -> None:
        """Fill either a single OTP input or multiple 1-digit OTP boxes."""
        locator = page.locator(otp_sel)
        count = locator.count()
        if count > 1 and len(otp_code) >= count:
            for idx in range(count):
                box = locator.nth(idx)
                box.click()
                box.fill(otp_code[idx])
        else:
            first = locator.first
            first.click()
            first.fill(otp_code)

    def _wait_until_authenticated(self, page, max_wait_ms: int = 15000) -> None:
        """Poll briefly for SPA login/2FA redirect to finish."""
        deadline_steps = max(1, max_wait_ms // 500)
        for _ in range(deadline_steps):
            page.wait_for_load_state("domcontentloaded")
            if not self._is_login_page(page):
                page.wait_for_load_state("networkidle")
                return
            page.wait_for_timeout(500)

    def _extract_balance(self, page) -> float:
        balance_sel = self.cfg.selectors["balance_text"]
        locator = page.locator(balance_sel)
        count = locator.count()
        for i in range(count):
            text = locator.nth(i).inner_text()
            amount = parse_euro_amount(text)
            if amount is not None:
                return amount

        # Inspect Coverflex _home wallet cards (React Native Web / Expo layout)
        cards = page.locator(".bg-cardSurface")
        benefit_keywords = ("benefício", "beneficio", "benefits", "flex", "saldo disponível", "available balance")
        meal_keywords = ("alimentação", "alimentacao", "meal", "refeição", "refeicao")
        non_wallet_keywords = ("seguro", "insurance", "descontos", "discounts")

        for i in range(cards.count()):
            card_text = cards.nth(i).inner_text().strip()
            lower = card_text.lower()
            if any(mk in lower for mk in meal_keywords) or any(nk in lower for nk in non_wallet_keywords):
                continue
            if any(bk in lower for bk in benefit_keywords):
                match = re.search(r"(\d[\d.,]*\s*€|€\s*\d[\d.,]*)", card_text)
                if match:
                    amount = parse_euro_amount(match.group(1))
                    if amount is not None:
                        return amount

        # If _home is loaded (e.g. Alimentação / Últimos movimentos visible) but no Benefits card is shown,
        # the user currently has 0.00 € in Benefits/Flex.
        body_lower = page.locator("body").inner_text().lower()
        if "últimos movimentos" in body_lower or "alimentação" in body_lower or "recent activity" in body_lower:
            return 0.0

        raise CoverflexScrapeError(
            f"Não foi possível extrair o saldo Coverflex com o seletor '{balance_sel}' (URL: {page.url}). "
            "Usa --save-debug-html debug.html para inspecionar o DOM e ajustar coverflex.selectors.balance_text."
        )

    def _extract_submitted_expenses(self, page) -> list[ExpenseItem]:
        rows_sel = self.cfg.selectors["expense_rows"]
        locator = page.locator(rows_sel)
        items: list[ExpenseItem] = []
        pending_keywords = ("pending", "pendente", "submitted", "submetid", "em análise", "approved", "aprovad")

        for i in range(locator.count()):
            row_text = locator.nth(i).inner_text().strip()
            lowered = row_text.lower()
            if not any(kw in lowered for kw in pending_keywords):
                continue

            amount = parse_euro_amount(row_text)
            if amount is None or amount <= 0:
                continue

            lines = [line.strip() for line in row_text.splitlines() if line.strip()]
            description = lines[0] if lines else "Despesa Coverflex"
            category = lines[1] if len(lines) > 1 else description
            items.append(
                ExpenseItem(
                    amount=abs(amount),
                    category=category,
                    description=description,
                    submitted_date=date.today(),
                    status="submitted",
                )
            )
        return items
