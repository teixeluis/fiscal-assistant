# AGENTS.md — Guia de Manutenção do `fiscal-assistant`

Este documento resume a arquitetura, decisões técnicas, restrições de ambiente e convenções do projeto `fiscal-assistant` para futuras sessões de manutenção.

## 1. Objetivo do Projeto

O `fiscal-assistant` estima quanto dinheiro (em EUR) ainda pode ser submetido em reembolsos **Coverflex** no ciclo salarial ativo, garantindo que:
1. O rendimento bruto tributável mensal (`base_taxable_salary + reembolsos tributáveis`) não ultrapasse o teto do escalão atual de retenção na fonte de **IRS (Portugal)** (`irs.py`).
2. O saldo disponível seja distribuído **equitativamente** pelos meses restantes até ao próximo bónus trimestral (`calculator.py`).

## 2. Restrições Críticas de Ambiente (HASSIO Standalone)

- O script é executado diariamente pelo **Home Assistant OS (HASSIO)** via `shell_command` (`home-assistant/fiscal_assistant.yaml`).
- O container Core do HASSIO corre em **Alpine Linux (musl)**, sem `.venv`, sem `pip install` persistente e sem browser/Chromium.
- **Regra obrigatória para o caminho de execução HASSIO (`ha_run.py`)**:
  - `ha_run.py` e todos os módulos que ele importa (`config.py`, `models.py`, `irs.py`, `calculator.py`, `coverflex.py`, `coverflex_http.py`, `notifiers.py`) **devem funcionar apenas com a biblioteca padrão do Python + `PyYAML`** (que já vem no Home Assistant Core).
  - Não adicionar imports de topo de dependências externas (`click`, `rich`, `requests`, etc.) fora de `cli.py` ou sem importação preguiçosa (*lazy import*, como em `notifiers.py` para `requests`).
  - O `shell_command` do Home Assistant tem **limite de 60 segundos**; manter `coverflex.timeout_seconds` conservador (ex.: `20`).
  - Nunca reintroduzir Playwright/Chromium no fluxo principal.

## 3. Estrutura de Ficheiros

```text
fiscal-assistant/
├── AGENTS.md
├── README.md
├── pyproject.toml                  # Dependências CLI (click, pyyaml, requests, rich) e dev (pytest)
├── config.example.yaml             # Template de configuração
├── ha_run.py                       # Runner standalone para HASSIO (stdlib + PyYAML, saída JSON)
├── home-assistant/
│   └── fiscal_assistant.yaml       # Pacote HA (shell_command + automação diária às 09:00)
├── src/fiscal_assistant/
│   ├── __init__.py
│   ├── models.py                   # Dataclasses imutáveis de domínio
│   ├── config.py                   # Carregamento e validação de config.yaml (incl. ${ENV_VAR})
│   ├── irs.py                      # Tabelas de retenção na fonte e margem fiscal
│   ├── calculator.py               # Ciclo salarial, classificação de categorias, plano equitativo
│   ├── coverflex.py                # Protocolo CoverflexClient, exceções, ManualCoverflexClient
│   ├── coverflex_http.py           # HttpCoverflexClient (API menhir-api.coverflex.com, stdlib)
│   ├── notifiers.py                # Telegram, Webhook, Email + serialização JSON/texto
│   └── cli.py                      # CLI Click/Rich: run, login, simulate, check-config
└── tests/
    ├── test_calculator.py
    ├── test_config.py
    ├── test_coverflex_and_notifiers.py
    ├── test_ha_run.py
    └── test_irs.py
```

## 4. Integração Coverflex (API HTTP `menhir-api.coverflex.com`)

Descobertas validadas contra a API real do Coverflex (`https://menhir-api.coverflex.com/api`):

- **Autenticação**: `Authorization: Bearer <token>` obtido de `localStorage`:
  - `cvrflx_flightdeck_token` → `token` em `session.json`
  - `cvrflx_flightdeck_refresh_token` → `refresh_token` em `session.json`
  - `cvrflx_flightdeck_user_agent_token` → `user_agent_token` em `session.json`
- **Renovação de sessão**: `POST /api/employee/sessions/renew` com `{"refresh_token": ...}` (e header `X-User-Agent-Token` quando presente). Ao receber `401` num `GET`, `HttpCoverflexClient` tenta renovar e reescreve `session.json` (permissões `600`).
  - Se a renovação falhar (`401`/`403`), lança `SessionExpiredError` (código de saída `3`), que o pacote Home Assistant trata com uma notificação específica.
  - **Importante no HASSIO**: o ficheiro `session.json` tem de estar num diretório gravável pelo Home Assistant (`/config/shell_scripts/fiscal-assistant/session.json`) para persistir o novo `token` após cada `sessions/renew`.
- **Saldo (`GET /api/employee/pockets`)**:
  - Os valores vêm em **cêntimos** (`balance.amount`, ex.: `3585` = `35.85 €`).
  - O pocket relevante é **`type == "benefits"`** (ignorar `type == "meals"` / Alimentação e `type == "main"`).
  - Nota: na UI web (`/_home`), o cartão de Benefícios pode não aparecer quando há saldo baixo/nulo, mas o endpoint `/api/employee/pockets` devolve o pocket `benefits` de forma fiável.
- **Movimentos (`GET /api/employee/movements?...`)**:
  - A API ignora filtros de data/estado; `HttpCoverflexClient._fetch_all_movements` percorre **todas as páginas** (`total_pages`, máx. 20 páginas de 50) para não perder movimentos dentro da janela do ciclo.
  - Filtrar apenas movimentos onde `pocket.type == "benefits"` e `status` esteja em `{"confirmed", "approved", "pending", "submitted", "in_review", "processing", "pending_approval"}`.
  - Excluir transferências de saldo para a empresa (`reconciliation_movement.type == "employee_to_company"` ou `"TRANSFER TO COMPANY ACCOUNT"` na descrição); não são reembolsos/despesas.
  - Reembolsos (`type == "refund"`, `is_debit == false`) são contabilizados como **montante negativo** para anular a despesa correspondente no mesmo ciclo; os restantes créditos (top-ups/bónus) são ignorados.
  - Os montantes também vêm em cêntimos (`amount.amount`); a data do ciclo é `executed_at`.

## 5. Regras de Negócio (IRS, Ciclo e Distribuição)

- **Dia limite de submissão (`schedule.submission_cutoff_day`)**:
  - Validado entre `1` e `15` (por defeito `10`).
  - Se `ref_date.day <= cutoff_day`, o ciclo ativo é o do mês corrente (`cutoff_date` nesse mês).
  - Se `ref_date.day > cutoff_day`, o fecho desse mês já passou e o ciclo ativo passa para o mês seguinte (incluindo transição dezembro → janeiro).
- **Distribuição equitativa (`months_until_next_bonus`)**:
  - `schedule.bonus_months` define os meses de depósito do bónus (ex.: `[1, 4, 7, 10]`).
  - `total_pool = balance + already_submitted_total`; `monthly_target = total_pool / months_until_next_bonus`; `remaining_equitable_allowance = max(0, monthly_target - already_submitted_total)`.
- **Classificação fiscal por categoria (`is_category_taxable`)**:
  - `categories.exempt` tem precedência sobre `categories.taxable` (comparação normalizada exata e depois por substring), com fallback para `categories.default_taxable` (`true` por defeito, conservador).
  - Slugs da API Coverflex (ex.: `education_training`, `health_wellbeing`, `internet_at_home_34854245`) são normalizados (separadores e sufixo numérico de empresa removidos); `config.yaml` inclui aliases ingleses correspondentes às categorias portuguesas.
- **Margem IRS (`compute_irs_headroom`)**:
  - Usa `irs.max_taxable_gross_salary` se definido; caso contrário usa `up_to` do escalão correspondente em `irs.brackets` (ou `DEFAULT_REFERENCE_BRACKETS`).
  - Subtrai `irs.safety_margin_eur` (por defeito `0.01 €`) para evitar atingir exatamente o limite do salto de escalão.
  - `recommended_remaining_total = min(balance, remaining_equitable_allowance)`
  - `recommended_remaining_taxable = min(recommended_remaining_total, remaining_fiscal_headroom)` (quando há teto).

## 6. Convenções de CLI, Códigos de Saída e Home Assistant

- **Códigos de saída** (partilhados entre `cli.py` e `ha_run.py`):
  - `0`: sucesso
  - `1`: erro Coverflex / rede (`CoverflexError`)
  - `2`: erro de configuração (`ConfigError`)
  - `3`: sessão expirada / requer novo `login` (`SessionExpiredError`)
- **Contrato JSON**:
  - Em modo `--json` (CLI) e sempre no `ha_run.py`, **mesmo os erros devem ser impressos em JSON válido no `stdout`** (`{"status": "error", "code": "...", "erro": "..."}`), porque a automação do Home Assistant faz `resposta.stdout | from_json({})`.
- **Rich markup**: ao imprimir exceções na CLI com `rich`, usar sempre `rich.markup.escape(str(exc))` para evitar que seletores ou strings com `[...]` sejam interpretados como tags Rich.

## 7. Segurança e Ficheiros Sensíveis

- **Nunca versionar** `config.yaml`, `session.json` nem dumps de debug.
- `session.json` contém tokens Bearer ativos e deve manter permissões `600`.
- Preferir `${ENV_VAR}` no `config.yaml` para tokens de notificação (`TELEGRAM_BOT_TOKEN`, `SMTP_PASSWORD`, etc.).

## 8. Testes

Executar sempre após alterações:

```bash
pytest -v
```

Ao adicionar novas funcionalidades:
- Manter os testes unitários offline (mockando chamadas HTTP).
- Testar também `ha_run.py` sem dependências do `cli.py` (para garantir compatibilidade com HASSIO).
