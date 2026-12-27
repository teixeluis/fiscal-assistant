"""Pure-HTTP Coverflex client (stdlib-only) for standalone HASSIO and PC execution."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Optional
import json
import os
import urllib.error
import urllib.request

from fiscal_assistant.coverflex import CoverflexScrapeError, SessionExpiredError
from fiscal_assistant.models import CoverflexSnapshot, ExpenseItem

API_BASE = "https://menhir-api.coverflex.com/api"
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
MOVEMENTS_PER_PAGE = 50
MAX_MOVEMENTS_PAGES = 20
MOVEMENTS_QUERY = (
    "/employee/movements?filters%5Bsubcategory_not_in%5D%5B%5D=budget_expiration"
    "&filters%5Bsubcategory_not_in%5D%5B%5D=budget_reset"
    "&filters%5Bsubcategory_not_in%5D%5B%5D=budget_removal"
)
INCLUDED_STATUSES = {
    "confirmed",
    "approved",
    "pending",
    "submitted",
    "in_review",
    "processing",
    "pending_approval",
}


def _is_company_transfer(mov: dict[str, Any]) -> bool:
    """Exclude employee-to-company balance cash-outs (not reimbursements/expenses)."""
    recon = mov.get("reconciliation_movement") or {}
    if isinstance(recon, dict) and str(recon.get("type") or "").lower() == "employee_to_company":
        return True
    return "TRANSFER TO COMPANY ACCOUNT" in str(mov.get("description") or "").upper()


class HttpCoverflexClient:
    """Fetches Coverflex balance and movements via menhir-api using a saved session JSON."""

    def __init__(
        self,
        session_path: str | Path,
        timeout_seconds: int = 20,
        username: Optional[str] = None,
        password: Optional[str] = None,
        api_url: str = API_BASE,
    ) -> None:
        self.session_path = Path(session_path).expanduser()
        self.timeout_seconds = timeout_seconds
        self.username = username
        self.password = password
        self.api_url = api_url.rstrip("/")

    def _load_session(self) -> dict[str, Any]:
        if not self.session_path.exists():
            raise SessionExpiredError(
                f"Ficheiro de sessão não encontrado em {self.session_path}. "
                "Executa 'fiscal-assistant login' no PC e copia o session.json."
            )
        try:
            data = json.loads(self.session_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise SessionExpiredError(f"Erro ao ler {self.session_path}: {exc}") from exc

        if not data.get("token"):
            raise SessionExpiredError(
                f"Token ausente em {self.session_path}. Executa 'fiscal-assistant login' novamente."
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

    def login_interactive(
        self,
        email: str,
        password: str,
        otp_prompt_fn: Callable[[Optional[str]], str],
    ) -> dict[str, Any]:
        """Authenticate via email/password + SMS OTP and trust the user-agent."""
        existing_ua = None
        if self.session_path.exists():
            try:
                existing_ua = json.loads(self.session_path.read_text(encoding="utf-8")).get("user_agent_token")
            except Exception:
                existing_ua = None

        body: dict[str, Any] = {"email": email, "password": password}
        extra_headers: dict[str, str] = {}
        if existing_ua:
            body["user_agent_token"] = existing_ua
            extra_headers["X-User-Agent-Token"] = existing_ua

        status, data = self._request_json(
            "POST",
            f"{self.api_url}/employee/sessions",
            body=body,
            extra_headers=extra_headers,
        )

        if status == 202:
            last_digits = data.get("phone_last_digits") if isinstance(data, dict) else None
            otp = otp_prompt_fn(last_digits).strip()
            status, data = self._request_json(
                "POST",
                f"{self.api_url}/employee/sessions",
                body={"email": email, "password": password, "otp": otp},
            )

        if status not in (200, 201) or not isinstance(data, dict) or not data.get("token"):
            raise CoverflexScrapeError(f"Falha no login Coverflex (HTTP {status}). Verifica credenciais ou código SMS.")

        token = data["token"]
        refresh_token = data.get("refresh_token")
        user_agent_token = data.get("user_agent_token") or existing_ua

        # Trust user-agent to obtain/refresh user_agent_token for future passwordless-2FA logins
        ua_status, ua_data = self._request_json(
            "POST",
            f"{self.api_url}/employee/sessions/trust-user-agent",
            token=token,
            body={},
        )
        if ua_status in (200, 201) and isinstance(ua_data, dict):
            token = ua_data.get("token") or token
            refresh_token = ua_data.get("refresh_token") or refresh_token
            user_agent_token = ua_data.get("user_agent_token") or user_agent_token

        session_data = {
            "token": token,
            "refresh_token": refresh_token,
            "user_agent_token": user_agent_token,
        }
        self._save_session(session_data)
        return session_data

    def _renew_session(self, session: dict[str, Any]) -> dict[str, Any]:
        refresh_token = session.get("refresh_token")
        if not refresh_token:
            raise SessionExpiredError(
                "Sessão Coverflex expirada e sem refresh_token. "
                "Executa 'fiscal-assistant login' no PC e atualiza o session.json."
            )

        extra = {}
        if session.get("user_agent_token"):
            extra["X-User-Agent-Token"] = session["user_agent_token"]

        status, data = self._request_json(
            "POST",
            f"{self.api_url}/employee/sessions/renew",
            token=session.get("token"),
            body={"refresh_token": refresh_token},
            extra_headers=extra,
        )
        if status in (401, 403):
            raise SessionExpiredError(
                "Sessão Coverflex expirada (refresh_token inválido). "
                "Executa 'fiscal-assistant login' no PC e atualiza o session.json."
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
                "Executa 'fiscal-assistant login' no PC e atualiza o session.json."
            )

        updated = {**session, "token": new_token, "refresh_token": new_refresh}
        self._save_session(updated)
        return updated

    def _relogin_with_trusted_ua(self, session: dict[str, Any]) -> Optional[dict[str, Any]]:
        """Try silent re-login using email/password + trusted user_agent_token."""
        ua_token = session.get("user_agent_token")
        if not (self.username and self.password and ua_token):
            return None

        status, data = self._request_json(
            "POST",
            f"{self.api_url}/employee/sessions",
            body={
                "email": self.username,
                "password": self.password,
                "user_agent_token": ua_token,
            },
            extra_headers={"X-User-Agent-Token": ua_token},
        )
        if status in (200, 201) and isinstance(data, dict) and data.get("token"):
            updated = {
                "token": data["token"],
                "refresh_token": data.get("refresh_token") or session.get("refresh_token"),
                "user_agent_token": data.get("user_agent_token") or ua_token,
            }
            self._save_session(updated)
            return updated

        if status == 202:
            raise SessionExpiredError(
                "Sessão e dispositivo confiável expirados (2FA SMS necessário). "
                "Executa 'fiscal-assistant login' no PC e atualiza o session.json."
            )
        return None

    def _get_authed(self, path: str, session: dict[str, Any]) -> tuple[Any, dict[str, Any]]:
        url = f"{self.api_url}{path}"
        status, data = self._request_json("GET", url, token=session.get("token"))
        if status == 401:
            try:
                session = self._renew_session(session)
            except SessionExpiredError:
                relogged = self._relogin_with_trusted_ua(session)
                if relogged is None:
                    raise
                session = relogged
            status, data = self._request_json("GET", url, token=session.get("token"))
        if status == 401:
            raise SessionExpiredError(
                "Sessão Coverflex expirada. Executa 'fiscal-assistant login' no PC e atualiza o session.json."
            )
        if status >= 400:
            raise CoverflexScrapeError(f"Erro HTTP {status} ao consultar {path}.")
        return data, session

    def _fetch_all_movements(self, session: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Fetch every page of movements (the API ignores date/status server-side filters)."""
        raw_list: list[dict[str, Any]] = []
        for page in range(1, MAX_MOVEMENTS_PAGES + 1):
            resp, session = self._get_authed(
                f"{MOVEMENTS_QUERY}&page={page}&per_page={MOVEMENTS_PER_PAGE}",
                session,
            )
            movs_obj = (resp.get("movements") or {}) if isinstance(resp, dict) else {}
            batch = movs_obj.get("list") or []
            if not isinstance(batch, list):
                break
            raw_list.extend(m for m in batch if isinstance(m, dict))
            if not batch:
                break

            try:
                total_pages = int(movs_obj["total_pages"]) if movs_obj.get("total_pages") is not None else None
            except (TypeError, ValueError):
                total_pages = None
            if total_pages is not None:
                if page >= total_pages:
                    break
            elif len(batch) < MOVEMENTS_PER_PAGE:
                break
        return raw_list, session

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

        raw_list, _ = self._fetch_all_movements(session)
        submitted_expenses: list[ExpenseItem] = []

        for mov in raw_list:
            pocket_type = (mov.get("pocket") or {}).get("type")
            if pocket_type != "benefits":
                continue

            if _is_company_transfer(mov):
                continue

            is_debit = bool(mov.get("is_debit", False))
            mov_type = str(mov.get("type") or "").lower()
            is_refund = not is_debit and mov_type == "refund"
            if not is_debit and not is_refund:
                continue

            status = str(mov.get("status") or "").lower()
            if status not in INCLUDED_STATUSES:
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
                    amount=-amount_eur if is_refund else amount_eur,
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
