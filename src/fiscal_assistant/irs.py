"""Portuguese IRS withholding bracket lookup and headroom calculation."""

from __future__ import annotations

from typing import Optional

from fiscal_assistant.config import IrsConfig
from fiscal_assistant.models import IrsBracket, IrsHeadroom

# Reference monthly IRS withholding brackets (Continente, Trabalho Dependente,
# Não Casado / Casado 2 titulares, 0 dependentes — estrutura ilustrativa).
# Users should verify and adjust these in config.yaml against the current
# Despacho das Tabelas de Retenção na Fonte da Autoridade Tributária.
DEFAULT_REFERENCE_BRACKETS: list[IrsBracket] = [
    IrsBracket(up_to=870.00, rate=0.00, parcela_abater=0.00, name="Escalão 1 (Isento)"),
    IrsBracket(up_to=992.00, rate=0.13, parcela_abater=113.10, name="Escalão 2"),
    IrsBracket(up_to=1074.00, rate=0.165, parcela_abater=147.82, name="Escalão 3"),
    IrsBracket(up_to=1136.00, rate=0.165, parcela_abater=147.82, name="Escalão 4"),
    IrsBracket(up_to=1187.00, rate=0.22, parcela_abater=210.30, name="Escalão 5"),
    IrsBracket(up_to=1787.00, rate=0.25, parcela_abater=245.91, name="Escalão 6"),
    IrsBracket(up_to=2078.00, rate=0.32, parcela_abater=371.00, name="Escalão 7"),
    IrsBracket(up_to=2432.00, rate=0.355, parcela_abater=443.73, name="Escalão 8"),
    IrsBracket(up_to=3305.00, rate=0.3872, parcela_abater=522.04, name="Escalão 9"),
    IrsBracket(up_to=5547.00, rate=0.4005, parcela_abater=566.00, name="Escalão 10"),
    IrsBracket(up_to=20221.00, rate=0.4495, parcela_abater=837.81, name="Escalão 11"),
    IrsBracket(up_to=None, rate=0.4717, parcela_abater=1286.72, name="Escalão 12 (Topo)"),
]


def get_sorted_brackets(cfg: IrsConfig) -> list[IrsBracket]:
    """Return configured brackets or default reference brackets, sorted by up_to."""
    brackets = cfg.brackets if cfg.brackets else DEFAULT_REFERENCE_BRACKETS
    return sorted(brackets, key=lambda b: (b.up_to is None, b.up_to or 0.0))


def find_bracket_index(salary: float, brackets: list[IrsBracket]) -> int:
    """Return the index of the bracket that applies to `salary`."""
    for idx, bracket in enumerate(brackets):
        if bracket.up_to is None or salary <= bracket.up_to:
            return idx
    return len(brackets) - 1


def compute_irs_headroom(cfg: IrsConfig, already_submitted_taxable: float) -> IrsHeadroom:
    """Compute how much taxable reimbursement fits before the IRS bracket increases."""
    brackets = get_sorted_brackets(cfg)
    base = cfg.base_taxable_salary
    idx = find_bracket_index(base, brackets)
    current = brackets[idx]
    next_bracket: Optional[IrsBracket] = brackets[idx + 1] if idx + 1 < len(brackets) else None

    ceiling = cfg.max_taxable_gross_salary if cfg.max_taxable_gross_salary is not None else current.up_to

    if ceiling is None:
        return IrsHeadroom(
            base_taxable_salary=base,
            current_bracket=current,
            next_bracket=next_bracket,
            bracket_ceiling=None,
            max_taxable_reimbursement=None,
            already_submitted_taxable=already_submitted_taxable,
            remaining_fiscal_headroom=None,
            exceeded_bracket=False,
        )

    max_reimbursement = max(0.0, round(ceiling - cfg.safety_margin_eur - base, 2))
    remaining = max(0.0, round(max_reimbursement - already_submitted_taxable, 2))
    exceeded = (base + already_submitted_taxable) > ceiling

    return IrsHeadroom(
        base_taxable_salary=base,
        current_bracket=current,
        next_bracket=next_bracket,
        bracket_ceiling=ceiling,
        max_taxable_reimbursement=max_reimbursement,
        already_submitted_taxable=already_submitted_taxable,
        remaining_fiscal_headroom=remaining,
        exceeded_bracket=exceeded,
    )
