"""Tests for Portuguese IRS bracket calculations."""

from fiscal_assistant.config import IrsConfig
from fiscal_assistant.irs import compute_irs_headroom
from fiscal_assistant.models import IrsBracket


def test_irs_headroom_within_bracket():
    cfg = IrsConfig(
        base_taxable_salary=1950.0,
        safety_margin_eur=0.01,
        brackets=[
            IrsBracket(up_to=1787.0, rate=0.25, name="E6"),
            IrsBracket(up_to=2078.0, rate=0.32, name="E7"),
            IrsBracket(up_to=2432.0, rate=0.355, name="E8"),
        ],
    )
    headroom = compute_irs_headroom(cfg, already_submitted_taxable=50.0)
    assert headroom.current_bracket.name == "E7"
    assert headroom.bracket_ceiling == 2078.0
    assert headroom.max_taxable_reimbursement == 127.99
    assert headroom.remaining_fiscal_headroom == 77.99
    assert headroom.exceeded_bracket is False


def test_irs_headroom_exceeded_bracket():
    cfg = IrsConfig(
        base_taxable_salary=2000.0,
        safety_margin_eur=0.01,
        brackets=[
            IrsBracket(up_to=2078.0, rate=0.32, name="E7"),
            IrsBracket(up_to=2432.0, rate=0.355, name="E8"),
        ],
    )
    headroom = compute_irs_headroom(cfg, already_submitted_taxable=100.0)
    assert headroom.remaining_fiscal_headroom == 0.0
    assert headroom.exceeded_bracket is True


def test_irs_headroom_explicit_ceiling_override():
    cfg = IrsConfig(
        base_taxable_salary=2000.0,
        max_taxable_gross_salary=2150.0,
        safety_margin_eur=1.0,
    )
    headroom = compute_irs_headroom(cfg, already_submitted_taxable=49.0)
    assert headroom.bracket_ceiling == 2150.0
    assert headroom.max_taxable_reimbursement == 149.0
    assert headroom.remaining_fiscal_headroom == 100.0


def test_irs_headroom_top_bracket_unlimited():
    cfg = IrsConfig(
        base_taxable_salary=25000.0,
        brackets=[
            IrsBracket(up_to=20221.0, rate=0.4495, name="E11"),
            IrsBracket(up_to=None, rate=0.4717, name="E12"),
        ],
    )
    headroom = compute_irs_headroom(cfg, already_submitted_taxable=500.0)
    assert headroom.bracket_ceiling is None
    assert headroom.remaining_fiscal_headroom is None
    assert headroom.exceeded_bracket is False
