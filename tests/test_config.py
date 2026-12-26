"""Tests for configuration loading and validation."""

from pathlib import Path
import pytest

from fiscal_assistant.config import ConfigError, load_config


def test_load_example_config():
    example = Path(__file__).resolve().parents[1] / "config.example.yaml"
    cfg = load_config(example)
    assert cfg.schedule.submission_cutoff_day == 10
    assert cfg.schedule.bonus_months == [1, 4, 7, 10]
    assert cfg.irs.base_taxable_salary == 1950.0


@pytest.mark.parametrize("cutoff", [0, 16, -1])
def test_invalid_submission_cutoff_day(tmp_path: Path, cutoff: int):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(f"schedule:\n  submission_cutoff_day: {cutoff}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="submission_cutoff_day"):
        load_config(cfg_file)


@pytest.mark.parametrize("cutoff", [1, 10, 15])
def test_valid_submission_cutoff_day(tmp_path: Path, cutoff: int):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(f"schedule:\n  submission_cutoff_day: {cutoff}\n", encoding="utf-8")
    cfg = load_config(cfg_file)
    assert cfg.schedule.submission_cutoff_day == cutoff


def test_env_var_expansion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("COVERFLEX_USER_TEST", "ana@example.com")
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text('coverflex:\n  username: "${COVERFLEX_USER_TEST}"\n', encoding="utf-8")
    cfg = load_config(cfg_file)
    assert cfg.coverflex.username == "ana@example.com"
