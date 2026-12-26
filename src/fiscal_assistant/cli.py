"""Command-line interface for fiscal-assistant."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Optional
import json
import sys
import click
from rich.console import Console
from rich.markup import escape as rich_escape
from rich.panel import Panel
from rich.table import Table

from fiscal_assistant.calculator import estimate_fiscal_allowance, resolve_payroll_cycle
from fiscal_assistant.config import ConfigError, load_config
from fiscal_assistant.coverflex import (
    CoverflexError,
    ManualCoverflexClient,
    SessionExpiredError,
)
from fiscal_assistant.coverflex_http import HttpCoverflexClient
from fiscal_assistant.irs import compute_irs_headroom
from fiscal_assistant.models import ExpenseItem, FiscalEstimate
from fiscal_assistant.notifiers import dispatch_notifications, estimate_to_dict

console = Console()


def _parse_date(date_str: Optional[str]) -> Optional[date]:
    if not date_str:
        return None
    return date.fromisoformat(date_str)


def _render_estimate(estimate: FiscalEstimate) -> None:
    irs = estimate.irs_headroom
    eq = estimate.equitable_plan

    table = Table(title=f"Fiscal Assistant — Ciclo {estimate.cycle.label}", show_header=False)
    table.add_column("Campo", style="cyan")
    table.add_column("Valor", style="bold")

    table.add_row("Data de referência", estimate.reference_date.isoformat())
    table.add_row("Fonte dos dados", estimate.source)
    table.add_row(
        "Fecho de submissão",
        f"{estimate.cycle.cutoff_date.isoformat()} ({estimate.cycle.days_remaining} dias restantes)",
    )
    table.add_row("Saldo Coverflex", f"{estimate.balance:.2f} €")
    table.add_row("Já submetido (tributável IRS)", f"{estimate.already_submitted_taxable:.2f} €")
    table.add_row("Já submetido (isento IRS)", f"{estimate.already_submitted_exempt:.2f} €")
    table.add_row(
        "Escalão IRS atual",
        f"{irs.current_bracket.name or 'Escalão'} ({irs.current_bracket.rate * 100:.2f}%)",
    )
    ceiling_str = f"{irs.bracket_ceiling:.2f} €" if irs.bracket_ceiling is not None else "Sem teto"
    table.add_row("Teto do escalão atual", ceiling_str)
    headroom_str = (
        f"{irs.remaining_fiscal_headroom:.2f} €"
        if irs.remaining_fiscal_headroom is not None
        else "Ilimitado"
    )
    table.add_row("Margem fiscal IRS restante", headroom_str)
    table.add_row(
        "Plano equitativo",
        f"{eq.monthly_target:.2f} €/mês ({eq.months_until_next_bonus} mês/meses até próximo bónus) | restante: {eq.remaining_equitable_allowance:.2f} €",
    )
    table.add_row(
        "Máximo recomendável (tributável)",
        f"[green]{estimate.recommended_remaining_taxable:.2f} €[/green]",
    )
    table.add_row(
        "Máximo recomendável (total c/ isentas)",
        f"{estimate.recommended_remaining_total:.2f} €",
    )

    console.print(table)
    for warning in estimate.warnings:
        console.print(Panel(warning, title="Aviso Fiscal", border_style="yellow"))


@click.group()
def main() -> None:
    """Fiscal Assistant — otimização de reembolsos Coverflex face ao IRS."""


@main.command()
@click.option("-c", "--config", "config_path", default="config.yaml", show_default=True, help="Caminho para o ficheiro YAML de configuração.")
@click.option("--non-interactive", is_flag=True, help="Modo cron/automático: falha sem pedir input se a sessão expirar.")
@click.option("--json", "as_json", is_flag=True, help="Imprime o resultado em formato JSON.")
@click.option("--no-notify", is_flag=True, help="Não enviar notificações configuradas.")
@click.option("--date", "ref_date_str", default=None, help="Data de referência (YYYY-MM-DD).")
@click.option("--balance", type=float, default=None, help="Override manual do saldo Coverflex (EUR).")
@click.option("--submitted-taxable", type=float, default=0.0, help="Override manual de despesas já submetidas tributáveis (EUR).")
@click.option("--submitted-exempt", type=float, default=0.0, help="Override manual de despesas já submetidas isentas (EUR).")
def run(
    config_path: str,
    non_interactive: bool,
    as_json: bool,
    no_notify: bool,
    ref_date_str: Optional[str],
    balance: Optional[float],
    submitted_taxable: float,
    submitted_exempt: float,
) -> None:
    """Consulta a API Coverflex (ou usa overrides manuais) e calcula o limite submissível."""
    try:
        cfg = load_config(config_path)
    except ConfigError as exc:
        if as_json:
            click.echo(json.dumps({"status": "error", "code": "config_error", "erro": str(exc)}, ensure_ascii=False))
        else:
            console.print(f"[red]Erro de configuração:[/red] {rich_escape(str(exc))}")
        sys.exit(2)

    ref_date = _parse_date(ref_date_str)

    try:
        if balance is not None:
            expenses: list[ExpenseItem] = []
            if submitted_taxable > 0:
                taxable_cat = cfg.categories.taxable[0] if cfg.categories.taxable else "telecom"
                expenses.append(ExpenseItem(amount=submitted_taxable, category=taxable_cat, description="Manual taxable"))
            if submitted_exempt > 0:
                exempt_cat = cfg.categories.exempt[0] if cfg.categories.exempt else "transport"
                expenses.append(ExpenseItem(amount=submitted_exempt, category=exempt_cat, description="Manual exempt"))
            client = ManualCoverflexClient(balance=balance, submitted_expenses=expenses)
        else:
            client = HttpCoverflexClient(
                session_path=cfg.coverflex.session_file,
                timeout_seconds=cfg.coverflex.timeout_seconds,
                username=cfg.coverflex.username,
                password=cfg.coverflex.password,
                api_url=cfg.coverflex.api_url,
            )

        snapshot = client.fetch_snapshot(non_interactive=non_interactive)
    except SessionExpiredError as exc:
        if not no_notify:
            dispatch_notifications(cfg.notifications, error_message=str(exc))
        if as_json:
            click.echo(json.dumps({"status": "error", "code": "session_expired", "erro": str(exc)}, ensure_ascii=False))
        else:
            console.print(f"[yellow]{rich_escape(str(exc))}[/yellow]")
        sys.exit(3)
    except CoverflexError as exc:
        if not no_notify:
            dispatch_notifications(cfg.notifications, error_message=str(exc))
        if as_json:
            click.echo(json.dumps({"status": "error", "code": "coverflex_error", "erro": str(exc)}, ensure_ascii=False))
        else:
            console.print(f"[red]Erro Coverflex:[/red] {rich_escape(str(exc))}")
        sys.exit(1)

    estimate = estimate_fiscal_allowance(snapshot, cfg, reference_date=ref_date)

    if as_json:
        click.echo(json.dumps(estimate_to_dict(estimate), indent=2, ensure_ascii=False))
    else:
        _render_estimate(estimate)

    if not no_notify:
        sent = dispatch_notifications(cfg.notifications, estimate=estimate)
        if sent and not as_json:
            console.print(f"[dim]Notificações enviadas: {', '.join(sent)}[/dim]")


@main.command()
@click.option("-c", "--config", "config_path", default="config.yaml", show_default=True)
def login(config_path: str) -> None:
    """Autentica no Coverflex via API HTTP (com 2FA SMS) e guarda session.json."""
    try:
        cfg = load_config(config_path)
    except ConfigError as exc:
        console.print(f"[red]Erro de configuração:[/red] {rich_escape(str(exc))}")
        sys.exit(2)

    email = cfg.coverflex.username or click.prompt("Email Coverflex")
    password = cfg.coverflex.password or click.prompt("Password Coverflex", hide_input=True)

    client = HttpCoverflexClient(
        session_path=cfg.coverflex.session_file,
        timeout_seconds=cfg.coverflex.timeout_seconds,
        username=email,
        password=password,
        api_url=cfg.coverflex.api_url,
    )

    def _prompt_otp(last_digits: Optional[str]) -> str:
        suffix = f" (enviado para ***{last_digits})" if last_digits else ""
        return click.prompt(f"Código SMS 2FA Coverflex{suffix}")

    try:
        client.login_interactive(email=email, password=password, otp_prompt_fn=_prompt_otp)
        console.print(
            f"[green]Sessão Coverflex guardada em:[/green] {cfg.coverflex.session_file} (permissões 600)"
        )
    except CoverflexError as exc:
        console.print(f"[red]Falha no login Coverflex:[/red] {rich_escape(str(exc))}")
        sys.exit(1)


@main.command()
@click.option("-c", "--config", "config_path", default="config.yaml", show_default=True)
@click.option("--balance", type=float, required=True, help="Saldo Coverflex atual (EUR).")
@click.option("--submitted-taxable", type=float, default=0.0, show_default=True, help="Despesas já submetidas tributáveis em IRS (EUR).")
@click.option("--submitted-exempt", type=float, default=0.0, show_default=True, help="Despesas já submetidas isentas de IRS (EUR).")
@click.option("--date", "ref_date_str", default=None, help="Data de referência (YYYY-MM-DD).")
@click.option("--json", "as_json", is_flag=True, help="Imprime em JSON.")
def simulate(
    config_path: str,
    balance: float,
    submitted_taxable: float,
    submitted_exempt: float,
    ref_date_str: Optional[str],
    as_json: bool,
) -> None:
    """Simula o cálculo fiscal sem aceder ao Coverflex."""
    try:
        cfg = load_config(config_path)
    except ConfigError as exc:
        console.print(f"[red]Erro de configuração:[/red] {rich_escape(str(exc))}")
        sys.exit(2)

    expenses: list[ExpenseItem] = []
    if submitted_taxable > 0:
        taxable_cat = cfg.categories.taxable[0] if cfg.categories.taxable else "telecom"
        expenses.append(ExpenseItem(amount=submitted_taxable, category=taxable_cat))
    if submitted_exempt > 0:
        exempt_cat = cfg.categories.exempt[0] if cfg.categories.exempt else "transport"
        expenses.append(ExpenseItem(amount=submitted_exempt, category=exempt_cat))

    snapshot = ManualCoverflexClient(balance=balance, submitted_expenses=expenses).fetch_snapshot()
    estimate = estimate_fiscal_allowance(snapshot, cfg, reference_date=_parse_date(ref_date_str))

    if as_json:
        click.echo(json.dumps(estimate_to_dict(estimate), indent=2, ensure_ascii=False))
    else:
        _render_estimate(estimate)


@main.command("check-config")
@click.option("-c", "--config", "config_path", default="config.yaml", show_default=True)
def check_config(config_path: str) -> None:
    """Valida o ficheiro de configuração e mostra o escalão IRS e próximo fecho."""
    try:
        cfg = load_config(config_path)
    except ConfigError as exc:
        console.print(f"[red]Configuração inválida:[/red] {exc}")
        sys.exit(2)

    headroom = compute_irs_headroom(cfg.irs, already_submitted_taxable=0.0)
    cycle = resolve_payroll_cycle(date.today(), cfg.schedule.submission_cutoff_day)

    console.print("[green]Configuração válida![/green]")
    console.print(f"Ciclo ativo: {cycle.label} (fecho a {cycle.cutoff_date.isoformat()}, faltam {cycle.days_remaining} dias)")
    console.print(
        f"Salário base tributável: {headroom.base_taxable_salary:.2f} € | "
        f"Escalão: {headroom.current_bracket.name or f'{headroom.current_bracket.rate*100:.2f}%'} | "
        f"Margem IRS máxima mensal: {headroom.max_taxable_reimbursement if headroom.max_taxable_reimbursement is not None else 'Ilimitado'}"
    )


if __name__ == "__main__":
    main()
