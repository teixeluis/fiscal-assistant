# fiscal-assistant

Assistente fiscal em Python para estimar quanto podes ainda submeter em reembolsos **Coverflex** no ciclo mensal atual antes de subir de escalão de retenção na fonte de **IRS** (Portugal), distribuindo o saldo de forma equitativa até ao próximo bónus trimestral.

## Funcionalidades

- **Consulta automática ao Coverflex (`https://my.coverflex.com/_home`)** via Playwright com perfil persistente de browser:
  - No primeiro login (ou quando a sessão expira), suporta **2FA por código SMS** interativamente (`fiscal-assistant login`).
  - Em execuções diárias (`--non-interactive`), reutiliza a sessão guardada e notifica se for necessário renovar o login.
- **Motor fiscal IRS (Portugal)**:
  - Tabelas de retenção na fonte configuráveis em YAML (inclui tabela de referência ilustrativa — ajusta para a tua situação oficial na AT) ou teto explícito (`max_taxable_gross_salary`).
  - Classificação configurável por categoria (`taxable` vs. `exempt`, com fallback conservador).
- **Ciclo mensal & distribuição equitativa**:
  - Dia limite de submissão configurável de `1` a `15` (`submission_cutoff_day`, por defeito `10`).
  - Distribui o saldo disponível pelos meses restantes até ao próximo depósito de bónus (`bonus_months`, ex. `[1, 4, 7, 10]`).
- **Notificações**: Telegram, Webhook (ex. Home Assistant / Slack / Discord) e Email (SMTP).

## Instalação

```bash
cd fiscal-assistant
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
playwright install chromium
```

Copia e edita a configuração:

```bash
cp config.example.yaml config.yaml
```

## Utilização

### 1. Validar configuração
```bash
fiscal-assistant check-config -c config.yaml
```

### 2. Primeiro login no Coverflex (com 2FA SMS)
```bash
fiscal-assistant login -c config.yaml
```

### 3. Simulação rápida (sem aceder ao Coverflex)
```bash
fiscal-assistant simulate -c config.yaml --balance 900 --submitted-taxable 50 --submitted-exempt 40
```

### 4. Execução diária automática (cron)
```bash
fiscal-assistant run -c /caminho/para/config.yaml --non-interactive
```

Exemplo de entrada `crontab -e` (todos os dias às 09:00):
```cron
0 9 * * * /caminho/para/fiscal-assistant/.venv/bin/fiscal-assistant run -c /caminho/para/fiscal-assistant/config.yaml --non-interactive >> /var/log/fiscal-assistant.log 2>&1
```

### 5. Agendamento e Home Assistant

O pacote [fiscal_assistant.yaml](home-assistant/fiscal_assistant.yaml) segue o padrão `shell_command` + `automation` + `persistent_notification.create` (execução diária às `09:00:00` locais):

1. Na pasta de configuração do Home Assistant, cria `/config/fiscal-assistant/`, copia para lá o projeto (com o `.venv` e Playwright/Chromium instalados no ambiente onde o Home Assistant Core corre) e o `config.yaml`.
2. Garante que `coverflex.session_dir` aponta para um diretório persistente e gravável pelo utilizador do Home Assistant (ex.: `/config/fiscal-assistant/browser_profile`) e faz o login inicial interativo com 2FA SMS (`fiscal-assistant login -c /config/fiscal-assistant/config.yaml`).
3. Copia [fiscal_assistant.yaml](home-assistant/fiscal_assistant.yaml) para `/config/packages/fiscal_assistant.yaml` (ou inclui em `configuration.yaml` dentro de `homeassistant.packages`).
4. Verifica a configuração e reinicia o Home Assistant. Podes testar manualmente abrindo a automação **Fiscal Assistant — calcular margem Coverflex/IRS** e escolhendo **Executar ações**.

> **Nota:** O `shell_command` do Home Assistant tem um limite de **60 segundos**; mantém `coverflex.timeout_ms` abaixo disso (ex.: `25000`).

## Testes

```bash
pytest
```

### Diagnóstico

```bash
fiscal-assistant run -c config.yaml --headed --save-debug-html debug.html
```
