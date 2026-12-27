"""Notification dispatchers (Telegram, Webhook, Email) and formatters."""

from __future__ import annotations

from email.message import EmailMessage
from typing import Any, Optional
import smtplib

from fiscal_assistant.config import (
    EmailNotifierConfig,
    NotificationsConfig,
    TelegramNotifierConfig,
    WebhookNotifierConfig,
)
from fiscal_assistant.models import FiscalEstimate


def estimate_to_dict(estimate: FiscalEstimate) -> dict[str, Any]:
    """Serialize a FiscalEstimate to a JSON-friendly dictionary."""
    irs = estimate.irs_headroom
    eq = estimate.equitable_plan
    return {
        "reference_date": estimate.reference_date.isoformat(),
        "source": estimate.source,
        "payroll_cycle": {
            "label": estimate.cycle.label,
            "window_start": estimate.cycle.window_start.isoformat(),
            "cutoff_date": estimate.cycle.cutoff_date.isoformat(),
            "days_remaining": estimate.cycle.days_remaining,
        },
        "balance_eur": estimate.balance,
        "already_submitted": {
            "taxable_eur": estimate.already_submitted_taxable,
            "exempt_eur": estimate.already_submitted_exempt,
            "total_eur": eq.already_submitted_total,
        },
        "irs": {
            "base_taxable_salary_eur": irs.base_taxable_salary,
            "current_bracket_name": irs.current_bracket.name,
            "current_bracket_rate": irs.current_bracket.rate,
            "bracket_ceiling_eur": irs.bracket_ceiling,
            "max_taxable_reimbursement_eur": irs.max_taxable_reimbursement,
            "remaining_fiscal_headroom_eur": irs.remaining_fiscal_headroom,
            "exceeded_bracket": irs.exceeded_bracket,
        },
        "equitable_plan": {
            "months_until_next_bonus": eq.months_until_next_bonus,
            "monthly_target_eur": eq.monthly_target,
            "remaining_equitable_allowance_eur": eq.remaining_equitable_allowance,
        },
        "recommended_remaining_taxable_eur": estimate.recommended_remaining_taxable,
        "recommended_remaining_total_eur": estimate.recommended_remaining_total,
        "warnings": estimate.warnings,
    }


def format_estimate_text(estimate: FiscalEstimate) -> str:
    """Format a concise Portuguese summary suitable for Telegram, email, or logs."""
    irs = estimate.irs_headroom
    eq = estimate.equitable_plan
    ceiling_str = f"{irs.bracket_ceiling:.2f} €" if irs.bracket_ceiling is not None else "Sem teto (escalão máximo)"
    headroom_str = (
        f"{irs.remaining_fiscal_headroom:.2f} €"
        if irs.remaining_fiscal_headroom is not None
        else "Ilimitado"
    )

    lines = [
        f"Fiscal Assistant — Ciclo {estimate.cycle.label}",
        f"Data: {estimate.reference_date.isoformat()} | Fecho: {estimate.cycle.cutoff_date.isoformat()} ({estimate.cycle.days_remaining} dias)",
        f"Saldo Coverflex: {estimate.balance:.2f} €",
        f"Já submetido neste ciclo: {eq.already_submitted_total:.2f} € (Tributável IRS: {estimate.already_submitted_taxable:.2f} € | Isento: {estimate.already_submitted_exempt:.2f} €)",
        f"Escalão IRS atual: {irs.current_bracket.name or f'{irs.current_bracket.rate*100:.2f}%'} (teto: {ceiling_str})",
        f"Margem fiscal IRS restante: {headroom_str}",
        f"Plano equitativo ({eq.months_until_next_bonus} mês/meses até próximo bónus): alvo {eq.monthly_target:.2f} €/mês | restante {eq.remaining_equitable_allowance:.2f} €",
        "",
        f"=> Podes submeter até {estimate.recommended_remaining_taxable:.2f} € em despesas tributáveis (ou {estimate.recommended_remaining_total:.2f} € no total com isentas) antes do fecho.",
    ]
    if estimate.warnings:
        lines.append("")
        lines.extend(f"AVISO: {w}" for w in estimate.warnings)
    return "\n".join(lines)


class TelegramNotifier:
    def __init__(self, cfg: TelegramNotifierConfig, timeout: int = 15) -> None:
        self.cfg = cfg
        self.timeout = timeout

    def send(self, text: str) -> None:
        import requests

        if not self.cfg.bot_token or not self.cfg.chat_id:
            raise ValueError("Telegram notifier enabled but bot_token or chat_id is missing.")
        url = f"https://api.telegram.org/bot{self.cfg.bot_token}/sendMessage"
        resp = requests.post(
            url,
            json={"chat_id": self.cfg.chat_id, "text": text},
            timeout=self.timeout,
        )
        resp.raise_for_status()


class WebhookNotifier:
    def __init__(self, cfg: WebhookNotifierConfig, timeout: int = 15) -> None:
        self.cfg = cfg
        self.timeout = timeout

    def send(self, payload: dict[str, Any]) -> None:
        import requests

        if not self.cfg.url:
            raise ValueError("Webhook notifier enabled but url is missing.")
        resp = requests.post(
            self.cfg.url,
            json=payload,
            headers=self.cfg.headers,
            timeout=self.timeout,
        )
        resp.raise_for_status()


class EmailNotifier:
    def __init__(self, cfg: EmailNotifierConfig, timeout: int = 15) -> None:
        self.cfg = cfg
        self.timeout = timeout

    def send(self, subject: str, body: str) -> None:
        if not self.cfg.from_addr or not self.cfg.to_addr:
            raise ValueError("Email notifier enabled but from_addr or to_addr is missing.")
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = self.cfg.from_addr
        msg["To"] = self.cfg.to_addr
        msg.set_content(body)

        with smtplib.SMTP(self.cfg.smtp_host, self.cfg.smtp_port, timeout=self.timeout) as smtp:
            if self.cfg.use_tls:
                smtp.starttls()
            if self.cfg.username and self.cfg.password:
                smtp.login(self.cfg.username, self.cfg.password)
            smtp.send_message(msg)


def dispatch_notifications(
    cfg: NotificationsConfig,
    estimate: Optional[FiscalEstimate] = None,
    error_message: Optional[str] = None,
) -> list[str]:
    """Send notifications to all enabled channels. Returns names of notified channels."""
    sent: list[str] = []
    if estimate is not None:
        text = format_estimate_text(estimate)
        subject = f"[Fiscal Assistant] Ciclo {estimate.cycle.label}: até {estimate.recommended_remaining_taxable:.2f} €"
        payload: dict[str, Any] = {"status": "ok", "summary": text, **estimate_to_dict(estimate)}
    elif error_message is not None:
        text = f"Fiscal Assistant — Ação necessária\n{error_message}"
        subject = "[Fiscal Assistant] Ação necessária"
        payload = {"status": "error", "error": error_message, "summary": text}
    else:
        return sent

    if cfg.telegram.enabled:
        TelegramNotifier(cfg.telegram).send(text)
        sent.append("telegram")

    if cfg.webhook.enabled:
        WebhookNotifier(cfg.webhook).send(payload)
        sent.append("webhook")

    if cfg.email.enabled:
        EmailNotifier(cfg.email).send(subject, text)
        sent.append("email")

    return sent
