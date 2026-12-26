#!/usr/bin/env python3
"""Standalone HASSIO runner (uses only Python stdlib + PyYAML, no venv/Playwright/click/rich)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from fiscal_assistant.calculator import estimate_fiscal_allowance  # noqa: E402
from fiscal_assistant.config import ConfigError, load_config  # noqa: E402
from fiscal_assistant.coverflex import CoverflexError, SessionExpiredError  # noqa: E402
from fiscal_assistant.coverflex_http import HttpCoverflexClient  # noqa: E402
from fiscal_assistant.notifiers import estimate_to_dict  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Fiscal Assistant standalone runner for HASSIO")
    parser.add_argument("-c", "--config", default="config.yaml", help="Caminho para config.yaml")
    parser.add_argument("--session", default=None, help="Caminho para session.json (opcional; usa coverflex.session_file)")
    args = parser.parse_args()

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(json.dumps({"status": "error", "code": "config_error", "erro": str(exc)}, ensure_ascii=False))
        return 2

    session_path = args.session or cfg.coverflex.session_file
    client = HttpCoverflexClient(
        session_path=session_path,
        timeout_seconds=cfg.coverflex.timeout_seconds,
        username=cfg.coverflex.username,
        password=cfg.coverflex.password,
        api_url=cfg.coverflex.api_url,
    )
    try:
        snapshot = client.fetch_snapshot(non_interactive=True)
    except SessionExpiredError as exc:
        print(json.dumps({"status": "error", "code": "session_expired", "erro": str(exc)}, ensure_ascii=False))
        return 3
    except CoverflexError as exc:
        print(json.dumps({"status": "error", "code": "coverflex_error", "erro": str(exc)}, ensure_ascii=False))
        return 1

    estimate = estimate_fiscal_allowance(snapshot, cfg)
    print(json.dumps(estimate_to_dict(estimate), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
