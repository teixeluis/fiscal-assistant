"""Pure-HTTP Coverflex client (stdlib-only) for standalone HASSIO execution."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional
import json
import os
import urllib.error
import urllib.request

from fiscal_assistant.coverflex import CoverflexScrapeError, SessionExpiredError
from fiscal_assistant.models import CoverflexSnapshot, ExpenseItem

API_BASE = "https://menhir-api.coverflex.com/api"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


class HttpCoverflexClient:
    """Fetches Coverflex balance and movements via menhir-api using a saved session JSON."""

    def __init__(self, session_path: str | Path, timeout_seconds: int = 20) -> None:
        self.session_path = Path(session_path).expanduser()
        self.timeout_seconds = timeout_seconds

    def _load_session(self) -> dict[str, Any]:
        if not self.session_path.exists():
            raise SessionExpiredError(
                f"Ficheiro de sessão não encontrado em {self.session_path}. "
                "Executa 'fiscal-assistant login' e 'fiscal-assistant export-session' no PC e copia o session.json."
            )
        try:
            data = json.loads(self.session_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise SessionExpiredError(f"Erro ao ler {self.session_path}: {exc}") from exc

        if not data.get("token"):
            raise SessionExpiredError(
                f"Token ausente em {self.session_path}. Executa 'fiscal-assistant export-session' novamente."
            )
        return data

    def _save_session(self, data: dict[str, Any]) -> None:
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        self.session_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        try:
            os.chmod(self.session_path, 0o600)
        except OSError:
            pass

    def _request_json(
        self,
        method: str,
        url: str,
        token: Optional[str] = None,
        body: Optional[dict[str, Any]] = None,
        extra_headers: Optional[dict[str, str]] = None,
    ) -> tuple[int, Any]:
        headers = {
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if extra_headers:
            headers.update(extra_headers)

        raw_body: Optional[bytes] = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            raw_body = json.dumps(body).encode("utf-8")

        req = urllib.request.Request(url, data=raw_body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                payload = resp.read().decode("utf-8")
                return resp.status, json.loads(payload) if payload else {}
        except urllib.error.HTTPError as err:
            payload = err.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(payload) if payload else {}
            except ValueError:
                parsed = {"raw": payload}
            return err.code, parsed
        except urllib.error.URLError as err:
            raise CoverflexScrapeError(f"Erro de rede ao contactar Coverflex ({url}): {err.reason}") from err

    def _renew_session(self, session: dict[str, Any]) -> dict[str, Any]:
        refresh_token = session.get("refresh_token")
        if not refresh_token:
            raise SessionExpiredError(
                "Sessão Coverflex expirada e sem refresh_token. "
                "Executa 'fiscal-assistant login' e 'fiscal-assistant export-session' no PC."
            )

        extra = {}
        if session.get("user_agent_token"):
            extra["X-User-Agent-Token"] = session["user_agent_token"]

        status, data = self._request_json(
            "POST",
            f"{API_BASE}/employee/sessions/renew",
            token=session.get("token"),
            body={"refresh_token": refresh_token},
            extra_headers=extra,
        )
        if status in (401, 403):
            raise SessionExpiredError(
                "Sessão Coverflex expirada (refresh_token inválido). "
                "Executa 'fiscal-assistant login' e 'fiscal-assistant export-session' no PC."
            )
        if status >= 400 or not isinstance(data, dict):
            raise CoverflexScrapeError(f"Falha ao renovar sessão Coverflex (HTTP {status}).")

        new_token = data.get("token") or data.get("access_token") or (data.get("session") or {}).get("token")
        new_refresh = (
            data.get("refresh_token")
            or (data.get("session") or {}).get("refresh_token")
            or refresh_token
        )
        if not new_token:
            raise SessionExpiredError(
                "Resposta de renovação Coverflex sem novo token. "
                "Executa 'fiscal-assistant login' e 'fiscal-assistant export-session' no PC."
            )

        updated = {**session, "token": new_token, "refresh_token": new_refresh}
        self._save_session(updated)
        return updated

    def _get_authed(self, path: str, session: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
        url = f"{API_BASE}{path}"
        status, data = self._request_json("GET", url, token=session.get("token"))
        if status == 401:
            session = self._renew_session(session)
            status, data = self._request_json("GET", url, token=session.get("token"))
        if status == 401:
            raise SessionExpiredError(
                "Sessão Coverflex expirada. Executa 'fiscal-assistant login' e 'fiscal-assistant export-session' no PC."
            )
        if status >= 400:
            raise CoverflexScrapeError(f"Erro HTTP {status} ao consultar {path}.")
        return data, session

    def fetch_snapshot(self, non_interactive: bool = False) -> CoverflexSnapshot:
        session = self._load_session()
        pockets_resp, session = self._get_authed("/employee/pockets", session)
        pockets = pockets_resp.get("pockets", []) if isinstance(pockets_resp, dict) else []

        benefits_balance = 0.0
        for pocket in pockets:
            if pocket.get("type") == "benefits":
                bal_obj = pocket.get("balance") or {}
                amount_cents = bal_obj.get("amount", 0)
                benefits_balance = round(float(amount_cents) / 100.0, 2)
                break

        movements_resp, _ = self._get_authed(
            "/employee/movements?filters%5Bsubcategory_not_in%5D%5B%5D=budget_expiration"
            "&filters%5Bsubcategory_not_in%5D%5B%5D=budget_reset"
            "&filters%5Bsubcategory_not_in%5D%5B%5D=budget_removal"
            "&page=1&per_page=30",
            session,
        )
        raw_list = (movements_resp.get("movements") or {}).get("list", []) if isinstance(movements_resp, dict) else []

        pending_statuses = {"pending", "submitted", "in_review", "processing", "pending_approval"}
        submitted_expenses: list[ExpenseItem] = []

        for mov in raw_list:
            pocket_type = (mov.get("pocket") or {}).get("type")
            if pocket_type != "benefits":
                continue

            status = str(mov.get("status") or "").lower()
            if status not in pending_statuses:
                continue

            amount_cents = (mov.get("amount") or {}).get("amount", 0)
            amount_eur = round(abs(float(amount_cents)) / 100.0, 2)
            if amount_eur <= 0:
                continue

            category = str(mov.get("category") or mov.get("name") or mov.get("description") or "benefits")
            description = str(mov.get("description") or mov.get("name") or "Coverflex")

            submitted_dt: Optional[date] = None
            executed_at = mov.get("executed_at")
            if isinstance(executed_at, str) and len(executed_at) >= 10:
                try:
                    submitted_dt = datetime.fromisoformat(executed_at.replace("Z", "+00:00")).date()
                except ValueError:
                    submitted_dt = None

            submitted_expenses.append(
                ExpenseItem(
                    amount=amount_eur,
                    category=category,
                    description=description,
                    submitted_date=submitted_dt,
                    status=status,
                )
            )

        return CoverflexSnapshot(
            balance=benefits_balance,
            submitted_expenses=submitted_expenses,
            source="coverflex_api",
        )
