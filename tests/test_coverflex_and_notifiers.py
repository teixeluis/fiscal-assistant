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


def test_http_client_paginates_all_movement_pages(tmp_path: Path):
    session_file = tmp_path / "session.json"
    session_file.write_text(json.dumps({"token": "tok", "refresh_token": "ref"}), encoding="utf-8")

    pockets_payload = {"pockets": [{"type": "benefits", "balance": {"amount": 1000}}]}

    def mov(amount_cents: int, day: str, status: str = "confirmed", **extra):
        return {
            "pocket": {"type": "benefits"},
            "is_debit": True,
            "status": status,
            "amount": {"amount": amount_cents},
            "category": "technology",
            "description": "Compra",
            "executed_at": f"2026-12-{day}T10:00:00Z",
            **extra,
        }

    page1 = [mov(1000 + i, f"{i + 1:02d}") for i in range(50)]
    page2 = [mov(2500, "26", status="pending"), mov(3000, "27")]
    client = HttpCoverflexClient(session_path=session_file)

    def fake_request(method, url, token=None, body=None, extra_headers=None):
        if url.endswith("/employee/pockets"):
            return 200, pockets_payload
        if "page=1" in url:
            return 200, {"movements": {"list": page1, "total_pages": 2, "total_results": 52}}
        if "page=2" in url:
            return 200, {"movements": {"list": page2, "total_pages": 2, "total_results": 52}}
        raise AssertionError(f"Unexpected URL: {url}")

    with patch.object(client, "_request_json", side_effect=fake_request):
        snap = client.fetch_snapshot()

    assert len(snap.submitted_expenses) == 52
    assert snap.submitted_expenses[-2].amount == 25.0
    assert snap.submitted_expenses[-2].status == "pending"
    assert snap.submitted_expenses[-1].amount == 30.0


def test_http_client_excludes_company_transfers_and_nets_refunds(tmp_path: Path):
    session_file = tmp_path / "session.json"
    session_file.write_text(json.dumps({"token": "tok"}), encoding="utf-8")

    pockets_payload = {"pockets": [{"type": "benefits", "balance": {"amount": 3585}}]}
    movements_payload = {
        "movements": {
            "list": [
                {
                    "pocket": {"type": "benefits"},
                    "is_debit": True,
                    "status": "confirmed",
                    "type": "transfer",
                    "amount": {"amount": 161416},
                    "category": None,
                    "name": None,
                    "description": "CVFXV57TWG7TJJGE TRANSFER TO COMPANY ACCOUNT 0FYE2D02P21R",
                    "reconciliation_movement": {"type": "employee_to_company"},
                    "executed_at": "2026-12-11T10:47:21Z",
                },
                {
                    "pocket": {"type": "benefits"},
                    "is_debit": True,
                    "status": "confirmed",
                    "type": "purchase",
                    "amount": {"amount": 3585},
                    "category": "education_training",
                    "description": "COMPRA PORTO EDITORA",
                    "executed_at": "2026-12-06T23:40:35Z",
                },
                {
                    "pocket": {"type": "benefits"},
                    "is_debit": False,
                    "status": "confirmed",
                    "type": "refund",
                    "amount": {"amount": 3585},
                    "category": "education_training",
                    "description": "DEVOLUCION PORTO EDITORA",
                    "executed_at": "2026-12-22T16:24:57Z",
                },
                {
                    "pocket": {"type": "benefits"},
                    "is_debit": False,
                    "status": "confirmed",
                    "type": "transfer",
                    "amount": {"amount": 50000},
                    "category": None,
                    "description": "COVERFLEX TOPUP",
                    "executed_at": "2026-12-01T10:00:00Z",
                },
            ],
            "total_pages": 1,
            "total_results": 4,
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
    assert snap.submitted_expenses[0].amount == 35.85
    assert snap.submitted_expenses[0].submitted_date == date(2026, 12, 6)
    assert snap.submitted_expenses[1].amount == -35.85
    assert snap.submitted_expenses[1].description == "DEVOLUCION PORTO EDITORA"
    assert snap.submitted_expenses[1].submitted_date == date(2026, 12, 22)
