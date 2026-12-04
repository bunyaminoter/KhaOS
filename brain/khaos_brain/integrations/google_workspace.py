"""Read-only Gmail and Google Calendar client using OAuth2 Desktop PKCE and httpx."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import threading
import time
import urllib.parse
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import httpx

from khaos_brain.config import get_config_dir

logger = logging.getLogger(__name__)

_GOOGLE_SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
)
_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
_GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
_CALENDAR_API = "https://www.googleapis.com/calendar/v3/calendars/primary"


def _make_pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _load_client_secrets(cred_path: Path) -> tuple[str, str]:
    if not cred_path.exists():
        raise RuntimeError(
            f"Google OAuth kimlik dosyası bulunamadı: {cred_path}. "
            "Google Cloud Console'dan 'Desktop app' OAuth Client JSON indirip bu yola kaydedin."
        )
    raw = json.loads(cred_path.read_text(encoding="utf-8-sig"))
    block = raw.get("installed") or raw.get("web") or raw
    client_id = str(block.get("client_id") or "").strip()
    client_secret = str(block.get("client_secret") or "").strip()
    if not client_id:
        raise RuntimeError(f"Geçersiz google_credentials.json (client_id eksik): {cred_path}")
    return client_id, client_secret


class GoogleWorkspaceClient:
    """Async Gmail + Google Calendar reader storing tokens safely in KhaOS config dir."""

    def __init__(
        self,
        *,
        config_dir: Path | None = None,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_s: float = 15.0,
    ) -> None:
        self._config_dir = config_dir
        self._external_client = client
        self._transport = transport
        self._timeout_s = timeout_s

    @property
    def config_dir(self) -> Path:
        return self._config_dir or get_config_dir()

    @property
    def credentials_path(self) -> Path:
        return self.config_dir / "google_credentials.json"

    @property
    def token_path(self) -> Path:
        return self.config_dir / "google_token.json"

    def _read_token(self) -> dict[str, Any]:
        if not self.token_path.exists():
            return {}
        try:
            data = json.loads(self.token_path.read_text(encoding="utf-8-sig"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _write_token(self, payload: dict[str, Any]) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        self.token_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def is_connected(self) -> bool:
        """Return True if a stored Google OAuth token is present."""
        tok = self._read_token()
        return bool(tok.get("refresh_token") or tok.get("access_token"))

    def _not_connected_response(self) -> dict[str, Any]:
        return {
            "connected": False,
            "setup_hint": (
                "Google hesabı bağlı değil. 'python -m khaos_brain --connect-google' komutuyla "
                "Gmail ve Takvim'i bağlayabilirsin."
            ),
        }

    def connect_interactive(self, *, timeout_s: float = 180.0) -> dict[str, Any]:
        """Run loopback OAuth2 PKCE consent flow in the user's browser and persist tokens."""
        client_id, client_secret = _load_client_secrets(self.credentials_path)
        verifier, challenge = _make_pkce_pair()
        state = secrets.token_urlsafe(16)
        result_box: dict[str, str] = {}
        done_event = threading.Event()

        class _CallbackHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                if qs.get("state", [""])[0] != state:
                    result_box["error"] = "OAuth state uyuşmazlığı."
                elif "error" in qs:
                    result_box["error"] = qs["error"][0]
                elif "code" in qs:
                    result_box["code"] = qs["code"][0]
                else:
                    result_box["error"] = "Yetkilendirme kodu alınamadı."

                body = (
                    "<html><body style='font-family:sans-serif;text-align:center;padding:48px'>"
                    "<h2>KhaOS Google Bağlantısı Tamamlandı</h2>"
                    "<p>Bu sekmeyi kapatabilirsin.</p></body></html>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                done_event.set()

        httpd = HTTPServer(("127.0.0.1", 0), _CallbackHandler)
        port = int(httpd.server_address[1])
        redirect_uri = f"http://127.0.0.1:{port}/callback"
        srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        srv_thread.start()
        try:
            params = urllib.parse.urlencode(
                {
                    "client_id": client_id,
                    "redirect_uri": redirect_uri,
                    "response_type": "code",
                    "scope": " ".join(_GOOGLE_SCOPES),
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                    "access_type": "offline",
                    "prompt": "consent",
                    "state": state,
                }
            )
            webbrowser.open(f"{_AUTH_ENDPOINT}?{params}")
            if not done_event.wait(timeout=timeout_s):
                raise RuntimeError("Google yetkilendirme zaman aşımına uğradı.")
        finally:
            httpd.shutdown()
            httpd.server_close()

        if "error" in result_box:
            raise RuntimeError(f"Google yetkilendirme hatası: {result_box['error']}")

        form = {
            "client_id": client_id,
            "code": result_box["code"],
            "code_verifier": verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
        if client_secret:
            form["client_secret"] = client_secret

        resp = httpx.post(_TOKEN_ENDPOINT, data=form, timeout=20.0)
        if resp.status_code >= 400:
            raise RuntimeError(f"Google token değişimi başarısız (HTTP {resp.status_code}): {resp.text[:250]}")
        tok = resp.json()
        expires_in = int(tok.get("expires_in") or 3600)
        saved = {
            "client_id": client_id,
            "client_secret": client_secret,
            "access_token": tok["access_token"],
            "refresh_token": tok.get("refresh_token", ""),
            "expires_at": time.time() + max(60, expires_in - 60),
            "scopes": list(_GOOGLE_SCOPES),
        }
        self._write_token(saved)
        return {"connected": True, "token_path": str(self.token_path)}

    def _get_http_client(self) -> tuple[httpx.AsyncClient, bool]:
        if self._external_client is not None:
            return self._external_client, False
        return httpx.AsyncClient(timeout=self._timeout_s, transport=self._transport), True

    async def _get_valid_access_token(self, client: httpx.AsyncClient) -> str | None:
        tok = self._read_token()
        if not tok:
            return None
        access = str(tok.get("access_token") or "")
        refresh = str(tok.get("refresh_token") or "")
        expires_at = float(tok.get("expires_at") or 0.0)

        if access and (expires_at == 0.0 or time.time() < expires_at):
            return access
        if not refresh:
            return access or None

        client_id = str(tok.get("client_id") or "")
        client_secret = str(tok.get("client_secret") or "")
        if not client_id and self.credentials_path.exists():
            client_id, client_secret = _load_client_secrets(self.credentials_path)
        if not client_id:
            return access or None

        form: dict[str, str] = {
            "client_id": client_id,
            "grant_type": "refresh_token",
            "refresh_token": refresh,
        }
        if client_secret:
            form["client_secret"] = client_secret

        resp = await client.post(_TOKEN_ENDPOINT, data=form)
        if resp.status_code >= 400:
            logger.warning("Google token yenileme başarısız: HTTP %s", resp.status_code)
            return None
        new_tok = resp.json()
        tok["access_token"] = new_tok["access_token"]
        tok["expires_at"] = time.time() + max(60, int(new_tok.get("expires_in") or 3600) - 60)
        self._write_token(tok)
        return str(tok["access_token"])

    async def list_messages(self, *, limit: int = 8, unread_only: bool = True) -> dict[str, Any]:
        """List recent Gmail message metadata (sender, subject, date, snippet)."""
        if not self.is_connected():
            return self._not_connected_response()

        lim = max(1, min(20, int(limit)))
        client, should_close = self._get_http_client()
        try:
            token = await self._get_valid_access_token(client)
            if not token:
                return self._not_connected_response()

            headers = {"Authorization": f"Bearer {token}"}
            params: dict[str, Any] = {"maxResults": lim}
            if unread_only:
                params["q"] = "is:unread"

            list_resp = await client.get(f"{_GMAIL_API}/messages", headers=headers, params=params)
            if list_resp.status_code == 401:
                return self._not_connected_response()
            if list_resp.status_code >= 400:
                return {"connected": True, "error": f"Gmail HTTP {list_resp.status_code}"}

            refs = list((list_resp.json() or {}).get("messages") or [])
            items: list[dict[str, str]] = []
            for ref in refs[:lim]:
                msg_id = ref.get("id")
                if not msg_id:
                    continue
                msg_resp = await client.get(
                    f"{_GMAIL_API}/messages/{msg_id}",
                    headers=headers,
                    params=[
                        ("format", "metadata"),
                        ("metadataHeaders", "From"),
                        ("metadataHeaders", "Subject"),
                        ("metadataHeaders", "Date"),
                    ],
                )
                if msg_resp.status_code >= 400:
                    continue
                mdata = msg_resp.json() or {}
                hdrs = {
                    str(h.get("name") or "").lower(): str(h.get("value") or "")
                    for h in ((mdata.get("payload") or {}).get("headers") or [])
                    if isinstance(h, dict)
                }
                items.append(
                    {
                        "id": str(msg_id),
                        "from": hdrs.get("from", ""),
                        "subject": hdrs.get("subject", "(Konusuz)"),
                        "date": hdrs.get("date", ""),
                        "snippet": str(mdata.get("snippet") or "")[:180],
                    }
                )
            return {
                "connected": True,
                "unread_only": unread_only,
                "count": len(items),
                "messages": items,
            }
        finally:
            if should_close:
                await client.aclose()

    async def list_calendar_events(self, *, days: int = 1, limit: int = 10) -> dict[str, Any]:
        """List upcoming events from primary Google Calendar for the next N days."""
        if not self.is_connected():
            return self._not_connected_response()

        n_days = max(1, min(14, int(days)))
        lim = max(1, min(30, int(limit)))
        now_utc = datetime.now(timezone.utc)
        end_utc = now_utc + timedelta(days=n_days)

        client, should_close = self._get_http_client()
        try:
            token = await self._get_valid_access_token(client)
            if not token:
                return self._not_connected_response()

            headers = {"Authorization": f"Bearer {token}"}
            params = {
                "singleEvents": "true",
                "orderBy": "startTime",
                "timeMin": now_utc.isoformat().replace("+00:00", "Z"),
                "timeMax": end_utc.isoformat().replace("+00:00", "Z"),
                "maxResults": str(lim),
            }
            resp = await client.get(f"{_CALENDAR_API}/events", headers=headers, params=params)
            if resp.status_code == 401:
                return self._not_connected_response()
            if resp.status_code >= 400:
                return {"connected": True, "error": f"Calendar HTTP {resp.status_code}"}

            raw_items = list((resp.json() or {}).get("items") or [])
            events: list[dict[str, str]] = []
            for ev in raw_items:
                if not isinstance(ev, dict):
                    continue
                start_obj = ev.get("start") or {}
                end_obj = ev.get("end") or {}
                events.append(
                    {
                        "summary": str(ev.get("summary") or "(Başlıksız Etkinlik)"),
                        "start": str(start_obj.get("dateTime") or start_obj.get("date") or ""),
                        "end": str(end_obj.get("dateTime") or end_obj.get("date") or ""),
                        "location": str(ev.get("location") or ""),
                    }
                )
            return {
                "connected": True,
                "days": n_days,
                "count": len(events),
                "events": events,
            }
        finally:
            if should_close:
                await client.aclose()
