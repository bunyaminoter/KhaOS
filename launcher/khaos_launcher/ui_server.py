"""Local authenticated HTTP + static UI server for pywebview Control Center."""

from __future__ import annotations

import json
import logging
import os
import secrets
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from khaos_launcher.manager import ServiceManager
from khaos_launcher.paths import get_logs_dir, read_brain_bridge_port, read_core_token
from khaos_launcher.startup import disable_startup, enable_startup, is_startup_enabled
from khaos_launcher.telemetry import TelemetryCollector, parse_log_entries, read_core_config

logger = logging.getLogger(__name__)

_MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}


def resolve_ui_dir() -> Path:
    """Locate static web UI assets in editable repo or PyInstaller bundle."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "khaos_launcher" / "ui"
        if bundled.is_dir():
            return bundled
    return Path(__file__).resolve().parent / "ui"


def _http_post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    timeout_s: float = 20.0,
) -> tuple[int, dict[str, Any]]:
    raw = json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=raw, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return int(resp.status), data if isinstance(data, dict) else {"data": data}
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
        except Exception:
            body = {"ok": False, "error": str(exc)}
        return int(exc.code), body
    except Exception as exc:
        return 503, {"ok": False, "error": str(exc)}


class _UIRequestHandler(BaseHTTPRequestHandler):
    server_version = "KhaOSControlCenter/1.0"

    def __init__(
        self,
        *args: Any,
        ui_server: LocalUIServer,
        **kwargs: Any,
    ) -> None:
        self._ui = ui_server
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        logger.debug("UIServer: " + format, *args)

    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _require_ui_token(self) -> bool:
        provided = self.headers.get("X-UI-Token") or ""
        if not provided or not secrets.compare_digest(provided, self._ui.ui_token):
            self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Unauthorized UI token"})
            return False
        return True

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(min(length, 262_144))
        if not raw:
            return {}
        parsed = json.loads(raw.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path.startswith("/api/"):
            if not self._require_ui_token():
                return
            if path == "/api/snapshot":
                self._send_json(200, self._ui.collector.get_snapshot(self._ui.manager))
                return
            if path == "/api/voice":
                self._send_json(200, self._ui.collector.get_voice_fast(self._ui.manager))
                return
            if path == "/api/logs":
                qs = urllib.parse.parse_qs(parsed.query)
                src = (qs.get("source") or ["all"])[0]
                lvl = (qs.get("level") or ["all"])[0]
                data = parse_log_entries(limit=300)
                entries = data["entries"]
                if src != "all":
                    entries = [e for e in entries if e["source"] == src]
                if lvl != "all":
                    entries = [e for e in entries if e["level"] == lvl]
                self._send_json(
                    200,
                    {
                        "entries": entries,
                        "errors": data["errors"],
                        "error_count": data["error_count"],
                    },
                )
                return
            if path == "/api/config":
                core_cfg = read_core_config()
                contacts = [
                    {"name": k, "phone": v}
                    for k, v in sorted((core_cfg.get("contacts") or {}).items())
                ]
                aliases = sorted((core_cfg.get("app_aliases") or {}).keys())
                self._send_json(
                    200,
                    {
                        "token": read_core_token() or "",
                        "contacts": contacts,
                        "app_aliases": aliases,
                        "ws_port": int(core_cfg.get("ws_port") or 8765),
                        "udp_port": int(core_cfg.get("udp_port") or 8766),
                        "brain_port": read_brain_bridge_port(),
                        "startup_enabled": is_startup_enabled(),
                    },
                )
                return
            self._send_json(404, {"ok": False, "error": "Unknown API endpoint"})
            return

        rel = "index.html" if path in {"/", ""} else path.lstrip("/")
        if "/" in rel or "\\" in rel or ".." in rel:
            self.send_error(403)
            return
        file_path = self._ui.ui_dir / rel
        if not file_path.is_file():
            self.send_error(404)
            return

        if rel == "index.html":
            html = file_path.read_text(encoding="utf-8")
            html = html.replace("__KHAOS_UI_TOKEN__", self._ui.ui_token)
            raw = html.encode("utf-8")
        else:
            raw = file_path.read_bytes()

        ctype = _MIME_TYPES.get(file_path.suffix.lower(), "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:
        if not self.path.startswith("/api/") or not self._require_ui_token():
            return

        try:
            body = self._read_json_body()
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
            return

        if self.path == "/api/action/start":
            threading.Thread(target=self._ui.manager.start_all, daemon=True).start()
            self._send_json(200, {"ok": True, "state": "starting"})
            return

        if self.path == "/api/action/stop":
            threading.Thread(target=self._ui.manager.stop_all, daemon=True).start()
            self._send_json(200, {"ok": True, "state": "stopped"})
            return

        if self.path == "/api/action/restart":
            threading.Thread(target=self._ui.manager.restart_all, daemon=True).start()
            self._send_json(200, {"ok": True, "state": "starting"})
            return

        if self.path == "/api/action/startup":
            enabled = bool(body.get("enabled"))
            if enabled:
                enable_startup(self._ui.startup_target)
            else:
                disable_startup()
            self._send_json(200, {"ok": True, "startup_enabled": is_startup_enabled()})
            return

        if self.path == "/api/action/open_logs":
            logs_dir = get_logs_dir()
            if hasattr(os, "startfile"):
                os.startfile(str(logs_dir))
            self._send_json(200, {"ok": True, "path": str(logs_dir)})
            return

        if self.path == "/api/action/clear_errors":
            err_file = get_logs_dir() / "errors.log"
            try:
                err_file.write_text("", encoding="utf-8")
            except OSError as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
                return
            self._send_json(200, {"ok": True})
            return

        if self.path == "/api/action/ask":
            text = str(body.get("text") or "").strip()
            if not text:
                self._send_json(400, {"ok": False, "error": "Komut boş olamaz"})
                return
            token = read_core_token() or ""
            bridge_port = read_brain_bridge_port()
            code, res = _http_post_json(
                f"http://127.0.0.1:{bridge_port}/ask",
                {"text": text},
                headers={"X-KhaOS-Token": token},
                timeout_s=45.0,
            )
            self._send_json(code, res)
            return

        if self.path == "/api/action/save_contact":
            name = str(body.get("name") or "").strip()
            phone = str(body.get("phone") or "").strip()
            if not name or not phone:
                self._send_json(400, {"ok": False, "error": "İsim ve telefon numarası zorunlu"})
                return
            core_cfg = read_core_config()
            ws_port = int(core_cfg.get("ws_port") or 8765)
            token = read_core_token() or ""
            code, res = _http_post_json(
                f"http://127.0.0.1:{ws_port}/actions/whatsapp.contact_save",
                {"name": name, "phone": phone},
                headers={"X-KhaOS-Token": token},
                timeout_s=6.0,
            )
            self._send_json(code, res)
            return

        self._send_json(404, {"ok": False, "error": "Unknown API action"})


class LocalUIServer:
    """Hosts the Control Center local web server on 127.0.0.1 with an ephemeral port."""

    def __init__(
        self,
        manager: ServiceManager,
        startup_target: Path,
        *,
        collector: TelemetryCollector | None = None,
        ui_dir: Path | None = None,
    ) -> None:
        self.manager = manager
        self.startup_target = startup_target
        self.collector = collector or TelemetryCollector()
        self.ui_dir = ui_dir or resolve_ui_dir()
        self.ui_token = secrets.token_urlsafe(24)
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    @property
    def index_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def start(self) -> None:
        if self._httpd is not None:
            return
        handler = partial(_UIRequestHandler, ui_server=self)
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._httpd.daemon_threads = True
        self.port = int(self._httpd.server_address[1])
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            name="khaos-ui-server",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            finally:
                self._httpd = None
                self._thread = None
