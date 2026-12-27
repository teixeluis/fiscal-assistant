"""Configuration loading and validation."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
import os
import yaml

from fiscal_assistant.models import IrsBracket


class ConfigError(ValueError):
    """Raised when configuration is invalid."""


@dataclass
class CoverflexConfig:
    api_url: str = "https://menhir-api.coverflex.com/api"
    session_file: Path = Path("session.json")
    timeout_seconds: int = 20
    username: Optional[str] = None
    password: Optional[str] = None


@dataclass
class IrsConfig:
    base_taxable_salary: float = 2000.0
    # Optional explicit ceiling override (e.g. if user already knows their exact threshold)
    max_taxable_gross_salary: Optional[float] = None
    # Safety margin in EUR below the bracket jump (e.g. 1.0 EUR)
    safety_margin_eur: float = 0.01
    # Custom brackets list; if empty, uses built-in reference Continente table
    brackets: list[IrsBracket] = field(default_factory=list)


@dataclass
class CategoriesConfig:
    taxable: list[str] = field(
        default_factory=lambda: ["telecom", "telecomunicações", "internet", "technology", "tecnologia"]
    )
    exempt: list[str] = field(
        default_factory=lambda: [
            "transport",
            "transportes",
            "transportation",
            "health",
            "saúde",
            "health_wellbeing",
            "childcare",
            "educação",
            "education",
            "education_training",
            "training",
        ]
    )
    default_taxable: bool = True


@dataclass
class ScheduleConfig:
    # Day of the current month until which previous month's expenses can be submitted (1..15)
    submission_cutoff_day: int = 10
    # Months when quarterly bonus is deposited (1..12). Default: Jan, Apr, Jul, Oct
    bonus_months: list[int] = field(default_factory=lambda: [1, 4, 7, 10])


@dataclass
class TelegramNotifierConfig:
    enabled: bool = False
    bot_token: Optional[str] = None
    chat_id: Optional[str] = None


@dataclass
class WebhookNotifierConfig:
    enabled: bool = False
    url: Optional[str] = None
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class EmailNotifierConfig:
    enabled: bool = False
    smtp_host: str = "localhost"
    smtp_port: int = 587
    use_tls: bool = True
    username: Optional[str] = None
    password: Optional[str] = None
    from_addr: Optional[str] = None
    to_addr: Optional[str] = None


@dataclass
class NotificationsConfig:
    telegram: TelegramNotifierConfig = field(default_factory=TelegramNotifierConfig)
    webhook: WebhookNotifierConfig = field(default_factory=WebhookNotifierConfig)
    email: EmailNotifierConfig = field(default_factory=EmailNotifierConfig)


@dataclass
class AppConfig:
    coverflex: CoverflexConfig = field(default_factory=CoverflexConfig)
    irs: IrsConfig = field(default_factory=IrsConfig)
    categories: CategoriesConfig = field(default_factory=CategoriesConfig)
    schedule: ScheduleConfig = field(default_factory=ScheduleConfig)
    notifications: NotificationsConfig = field(default_factory=NotificationsConfig)

    def validate(self) -> None:
        if not (1 <= self.schedule.submission_cutoff_day <= 15):
            raise ConfigError(
                f"submission_cutoff_day must be between 1 and 15, got {self.schedule.submission_cutoff_day}"
            )
        if not self.schedule.bonus_months or any(not (1 <= m <= 12) for m in self.schedule.bonus_months):
            raise ConfigError("bonus_months must be a non-empty list of months (1..12)")
        if self.irs.base_taxable_salary < 0:
            raise ConfigError("base_taxable_salary must be >= 0")
        if self.irs.safety_margin_eur < 0:
            raise ConfigError("safety_margin_eur must be >= 0")
        if self.irs.max_taxable_gross_salary is not None and self.irs.max_taxable_gross_salary < 0:
            raise ConfigError("max_taxable_gross_salary must be >= 0")


def _expand_env(value: Any) -> Any:
    """Resolve ${ENV_VAR} references in string values."""
    if isinstance(value, str) and value.startswith("${") and value.endswith("}"):
        env_name = value[2:-1]
        return os.environ.get(env_name)
    return value


def load_config(path: str | Path) -> AppConfig:
    """Load configuration from a YAML file and validate it."""
    config_path = Path(path).expanduser()
    if not config_path.exists():
        raise ConfigError(f"Configuration file not found: {config_path}")

    with config_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    if not isinstance(raw, dict):
        raise ConfigError("Configuration root must be a YAML mapping")

    cf_raw = raw.get("coverflex", {}) or {}
    default_cf = CoverflexConfig()
    timeout_seconds = int(
        cf_raw.get(
            "timeout_seconds",
            max(1, int(cf_raw["timeout_ms"]) // 1000) if cf_raw.get("timeout_ms") is not None else default_cf.timeout_seconds,
        )
    )
    coverflex = CoverflexConfig(
        api_url=str(cf_raw.get("api_url", default_cf.api_url)),
        session_file=Path(cf_raw.get("session_file", str(default_cf.session_file))).expanduser(),
        timeout_seconds=timeout_seconds,
        username=_expand_env(cf_raw.get("username") or cf_raw.get("email")) or os.environ.get("COVERFLEX_USERNAME"),
        password=_expand_env(cf_raw.get("password")) or os.environ.get("COVERFLEX_PASSWORD"),
    )

    irs_raw = raw.get("irs", {}) or {}
    brackets = [
        IrsBracket(
            up_to=float(b["up_to"]) if b.get("up_to") is not None else None,
            rate=float(b["rate"]),
            parcela_abater=float(b.get("parcela_abater", 0.0)),
            name=str(b.get("name", "")),
        )
        for b in (irs_raw.get("brackets") or [])
    ]
    irs = IrsConfig(
        base_taxable_salary=float(irs_raw.get("base_taxable_salary", 2000.0)),
        max_taxable_gross_salary=(
            float(irs_raw["max_taxable_gross_salary"])
            if irs_raw.get("max_taxable_gross_salary") is not None
            else None
        ),
        safety_margin_eur=float(irs_raw.get("safety_margin_eur", 0.01)),
        brackets=brackets,
    )

    cat_raw = raw.get("categories", {}) or {}
    default_cat = CategoriesConfig()
    categories = CategoriesConfig(
        taxable=[str(c).strip().lower() for c in cat_raw.get("taxable", default_cat.taxable)],
        exempt=[str(c).strip().lower() for c in cat_raw.get("exempt", default_cat.exempt)],
        default_taxable=bool(cat_raw.get("default_taxable", default_cat.default_taxable)),
    )

    sched_raw = raw.get("schedule", {}) or {}
    default_sched = ScheduleConfig()
    schedule = ScheduleConfig(
        submission_cutoff_day=int(sched_raw.get("submission_cutoff_day", default_sched.submission_cutoff_day)),
        bonus_months=sorted({int(m) for m in sched_raw.get("bonus_months", default_sched.bonus_months)}),
    )

    notif_raw = raw.get("notifications", {}) or {}
    tg_raw = notif_raw.get("telegram", {}) or {}
    wh_raw = notif_raw.get("webhook", {}) or {}
    em_raw = notif_raw.get("email", {}) or {}
    notifications = NotificationsConfig(
        telegram=TelegramNotifierConfig(
            enabled=bool(tg_raw.get("enabled", False)),
            bot_token=_expand_env(tg_raw.get("bot_token")) or os.environ.get("TELEGRAM_BOT_TOKEN"),
            chat_id=_expand_env(tg_raw.get("chat_id")) or os.environ.get("TELEGRAM_CHAT_ID"),
        ),
        webhook=WebhookNotifierConfig(
            enabled=bool(wh_raw.get("enabled", False)),
            url=_expand_env(wh_raw.get("url")),
            headers={str(k): str(_expand_env(v)) for k, v in (wh_raw.get("headers") or {}).items()},
        ),
        email=EmailNotifierConfig(
            enabled=bool(em_raw.get("enabled", False)),
            smtp_host=str(em_raw.get("smtp_host", "localhost")),
            smtp_port=int(em_raw.get("smtp_port", 587)),
            use_tls=bool(em_raw.get("use_tls", True)),
            username=_expand_env(em_raw.get("username")),
            password=_expand_env(em_raw.get("password")),
            from_addr=_expand_env(em_raw.get("from_addr")),
            to_addr=_expand_env(em_raw.get("to_addr")),
        ),
    )

    cfg = AppConfig(
        coverflex=coverflex,
        irs=irs,
        categories=categories,
        schedule=schedule,
        notifications=notifications,
    )
    cfg.validate()
    return cfg
