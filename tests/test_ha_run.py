"""Tests for the HASSIO standalone runner (stdlib + PyYAML only)."""

import json
import subprocess
import sys
from pathlib import Path

from fiscal_assistant.models import CoverflexSnapshot, ExpenseItem


ROOT = Path(__file__).resolve().parents[1]


def test_ha_run_does_not_import_cli_dependencies():
    code = (
        "import sys, ha_run; "
        "assert 'click' not in sys.modules; "
        "assert 'rich' not in sys.modules"
    )
    env = {"PYTHONPATH": str(ROOT / "src")}
    res = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=env,
    )
    assert res.returncode == 0, res.stderr


def test_ha_run_json_output_offline(tmp_path: Path, monkeypatch, capsys):
    sys.path.insert(0, str(ROOT))
    import ha_run

    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "irs:\n  base_taxable_salary: 1950.0\n"
        "schedule:\n  submission_cutoff_day: 10\n  bonus_months: [1, 4, 7, 10]\n",
        encoding="utf-8",
    )

    fake_snapshot = CoverflexSnapshot(
        balance=100.0,
        submitted_expenses=[
            ExpenseItem(amount=40.0, category="telecom", submitted_date=None),
        ],
        source="coverflex_api",
    )
    monkeypatch.setattr(
        ha_run.HttpCoverflexClient,
        "fetch_snapshot",
        lambda self, non_interactive=False: fake_snapshot,
    )

    monkeypatch.setattr(
        sys,
        "argv",
        ["ha_run.py", "-c", str(config_file), "--session", str(tmp_path / "session.json")],
    )
    code = ha_run.main()
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["source"] == "coverflex_api"
    assert payload["already_submitted"]["taxable_eur"] == 40.0
