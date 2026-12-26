# fiscal-assistant

Assistente fiscal em Python (100% HTTP puro) para estimar quanto podes ainda submeter em reembolsos **Coverflex** no ciclo mensal atual antes de subir de escalão de retenção na fonte de **IRS** (Portugal), distribuindo o saldo de forma equitativa até ao próximo bónus trimestral.

## Funcionalidades

- **Consulta ao Coverflex via API HTTP pura (`https://menhir-api.coverflex.com/api`)**:
  - Sem browser, sem Playwright e sem Chromium.
  - Consulta diretamente os endpoints `pockets` (saldo do pocket `benefits`) e `movements` (despesas pendentes), renovando automaticamente o token via `sessions/renew`.
- **Motor fiscal IRS (Portugal)**:
  - Tabelas de retenção na fonte configuráveis em YAML (inclui tabela de referência ilustrativa — ajusta para a tua situação oficial na AT) ou teto explícito (`max_taxable_gross_salary`).
  - Classificação configurável por categoria (`taxable` vs. `exempt`, com fallback conservador).
- **Ciclo mensal & distribuição equitativa**:
  - Dia limite de submissão configurável de `1` a `15` (`submission_cutoff_day`, por defeito `10`).
  - Distribui o saldo disponível pelos meses restantes até ao próximo depósito de bónus (`bonus_months`, ex. `[1, 4, 7, 10]`).
- **Notificações**: Telegram, Webhook e Email (SMTP), além de notificação nativa no Home Assistant.

## Instalação no PC

A forma mais rápida é usar o wrapper [fiscal-assistant.sh](fiscal-assistant.sh), que cria o `.venv` e instala as dependências automaticamente na primeira execução:

```bash
cd fiscal-assistant
chmod +x fiscal-assistant.sh
cp config.example.yaml config.yaml
```

*(Se preferires ativar o ambiente manualmente: `python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"`.)*

## Utilização manual no PC

Todos os argumentos passados a `./fiscal-assistant.sh` são encaminhados diretamente para o CLI Python:

### 1. Validar configuração
```bash
./fiscal-assistant.sh check-config -c config.yaml
```

### 2. Guardar sessão inicial (`session.json`)
```bash
./fiscal-assistant.sh login -c config.yaml
```
Guarda os tokens `cvrflx_flightdeck_token` e `cvrflx_flightdeck_refresh_token` em `session.json` (permissões `600`). A partir daí, o `sessions/renew` mantém a sessão ativa automaticamente.

### 3. Pedidos reais ao Coverflex (no PC)

- **Via CLI (tabela formatada no terminal, sem enviar notificações)**:
  ```bash
  ./fiscal-assistant.sh run -c config.yaml --no-notify
  ```
- **Via CLI em JSON**:
  ```bash
  ./fiscal-assistant.sh run -c config.yaml --json --no-notify
  ```
- **Via runner standalone (mesmo script usado no HASSIO)**:
  ```bash
  python3 ha_run.py -c config.yaml --session session.json
  ```

### 4. Simular e testar cenários (sem aceder ao Coverflex)

```bash
./fiscal-assistant.sh simulate -c config.yaml --balance 900 --submitted-taxable 50 --submitted-exempt 40
./fiscal-assistant.sh simulate -c config.yaml --balance 900 --submitted-taxable 50 --date 2026-12-26 --json
```
Também podes passar overrides manuais diretamente ao `run`:
```bash
./fiscal-assistant.sh run -c config.yaml --balance 900 --submitted-taxable 50 --no-notify
```

## Execução periódica

### Opção A — HASSIO standalone (Home Assistant OS)

O pacote [fiscal_assistant.yaml](home-assistant/fiscal_assistant.yaml) corre **100% standalone no HASSIO** usando apenas `python3` + `PyYAML` (sem `.venv` nem Playwright):

1. Copia para `/config/shell_scripts/fiscal-assistant/` no HASSIO:
   - `ha_run.py`
   - `src/`
   - `config.yaml`
   - `session.json` (com permissões `600`, gravável pelo HASSIO para guardar renovações automáticas de token via `sessions/renew`)
2. Copia [fiscal_assistant.yaml](home-assistant/fiscal_assistant.yaml) para `/config/packages/fiscal_assistant.yaml` (ou inclui em `configuration.yaml` dentro de `homeassistant.packages`).
3. Verifica a configuração e reinicia o Home Assistant. Podes testar manualmente abrindo a automação **Fiscal Assistant — calcular margem Coverflex/IRS** e escolhendo **Executar ações**.

### Opção B — Cron num servidor Linux

```cron
0 9 * * * /caminho/para/fiscal-assistant/.venv/bin/fiscal-assistant run -c /caminho/para/fiscal-assistant/config.yaml --non-interactive >> /var/log/fiscal-assistant.log 2>&1
```

## Testes

```bash
pytest
```
