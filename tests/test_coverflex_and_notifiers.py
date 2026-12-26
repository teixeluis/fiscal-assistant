"""Tests for Coverflex parsing, notifiers, and CLI commands."""

from pathlib import Path
from unittest.mock import MagicMock, patch
from click.testing import CliRunner

from fiscal_assistant.cli import main
from fiscal_assistant.config import (
    NotificationsConfig,
    TelegramNotifierConfig,
    WebhookNotifierConfig,
)
from fiscal_assistant.coverflex import parse_euro_amount
from fiscal_assistant.notifiers import dispatch_notifications


def test_parse_euro_amount():
    assert parse_euro_amount("1.234,56 €") == 1234.56
    assert parse_euro_amount("250,00€") == 250.0
    assert parse_euro_amount("1,234.56 EUR") == 1234.56
    assert parse_euro_amount("99.50") == 99.5
    assert parse_euro_amount("sem valor") is None


def test_dispatch_notifications_telegram_and_webhook():
    cfg = NotificationsConfig(
        telegram=TelegramNotifierConfig(enabled=True, bot_token="tok", chat_id="123"),
        webhook=WebhookNotifierConfig(enabled=True, url="https://example.com/hook"),
    )
    mock_resp = MagicMock()
    mock_resp.raise_for_status.return_value = None

    with patch("fiscal_assistant.notifiers.requests.post", return_value=mock_resp) as post_mock:
        sent = dispatch_notifications(cfg, error_message="Sessão expirada")

    assert sent == ["telegram", "webhook"]
    assert post_mock.call_count == 2


def test_cli_check_config_and_simulate():
    example = str(Path(__file__).resolve().parents[1] / "config.example.yaml")
    runner = CliRunner()

    res_check = runner.invoke(main, ["check-config", "-c", example])
    assert res_check.exit_code == 0
    assert "Configuração válida" in res_check.output

    res_sim = runner.invoke(
        main,
        [
            "simulate",
            "-c",
            example,
            "--balance",
            "850",
            "--submitted-taxable",
            "50",
            "--date",
            "2026-12-26",
            "--json",
        ],
    )
    assert res_sim.exit_code == 0
    assert '"recommended_remaining_taxable_eur": 77.99' in res_sim.output
