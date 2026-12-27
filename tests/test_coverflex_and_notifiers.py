"""Tests for Coverflex parsing, notifiers, and CLI commands."""

import json
from datetime import date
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
from fiscal_assistant.coverflex_http import HttpCoverflexClient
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

    with patch("requests.post", return_value=mock_resp) as post_mock:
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


def test_http_client_filters_benefits_debits_and_confirmed(tmp_path: Path):
    session_file = tmp_path / "session.json"
    session_file.write_text(json.dumps({"token": "tok", "refresh_token": "ref"}), encoding="utf-8")

    pockets_payload = {
        "pockets": [
            {"type": "meals", "balance": {"amount": 15471}},
            {"type": "benefits", "balance": {"amount": 3585}},
        ]
    }
    movements_payload = {
        "movements": {
            "list": [
                {
                    "pocket": {"type": "benefits"},
                    "is_debit": True,
                    "status": "confirmed",
                    "amount": {"amount": 4500},
                    "category": "telecom",
                    "description": "Internet Casa",
                    "executed_at": "2026-12-18T10:00:00Z",
                },
                {
                    "pocket": {"type": "benefits"},
                    "is_debit": True,
                    "status": "pending",
                    "amount": {"amount": 2500},
                    "category": "health",
                    "description": "Farmácia",
                    "executed_at": "2026-12-20T10:00:00Z",
                },
                {
                    "pocket": {"type": "benefits"},
                    "is_debit": False,
                    "status": "confirmed",
                    "amount": {"amount": 50000},
                    "category": None,
                    "description": "Bónus Trimestral",
                    "executed_at": "2026-12-15T10:00:00Z",
                },
                {
                    "pocket": {"type": "benefits"},
                    "is_debit": True,
                    "status": "rejected",
                    "amount": {"amount": 9900},
                    "category": "technology",
                    "description": "Rejeitada",
                    "executed_at": "2026-12-19T10:00:00Z",
                },
                {
                    "pocket": {"type": "meals"},
                    "is_debit": True,
                    "status": "confirmed",
                    "amount": {"amount": 2048},
                    "category": "meals",
                    "description": "Lidl",
                    "executed_at": "2026-12-16T10:00:00Z",
                },
            ]
        }
    }

    client = HttpCoverflexClient(session_path=session_file)

    def fake_request(method, url, token=None, body=None, extra_headers=None):
        if url.endswith("/employee/pockets"):
            return 200, pockets_payload
        return 200, movements_payload

    with patch.object(client, "_request_json", side_effect=fake_request):
        snap = client.fetch_snapshot()

    assert snap.balance == 35.85
    assert len(snap.submitted_expenses) == 2
    assert snap.submitted_expenses[0].amount == 45.0
    assert snap.submitted_expenses[0].status == "confirmed"
    assert snap.submitted_expenses[0].submitted_date == date(2026, 12, 18)
    assert snap.submitted_expenses[1].amount == 25.0
    assert snap.submitted_expenses[1].status == "pending"
