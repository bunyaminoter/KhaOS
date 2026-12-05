"""Local authenticated HTTP + static UI server for pywebview Control Center."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import subprocess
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
from khaos_launcher.memory_bridge import delete_memory, query_memories, save_memory
from khaos_launcher.paths import (
    get_config_dir,
    get_logs_dir,
    get_venv_python,
    read_brain_bridge_port,
    read_core_token,
)
from khaos_launcher.startup import disable_startup, enable_startup, is_startup_enabled
from khaos_launcher.telemetry import (
    TelemetryCollector,
    mark_errors_cleared,
    parse_log_entries,
    read_brain_config,
    read_core_config,
)
from khaos_launcher.weather import WeatherService

logger = logging.getLogger(__name__)

_ALLOWED_CORE_ACTIONS = frozenset(
    {
        "volume.set",
        "volume.get",
        "volume.mute",
        "media.play_pause",
        "media.next",
        "media.previous",
        "media.stop",
        "apps.open",
        "system.screenshot",
    }
)
_BRAIN_ALLOWED_FIELDS = (
    "provider",
    "groq_model",
    "gemini_model",
    "gemini_smart_model",
    "gemini_hybrid_routing",
    "ollama_model",
    "ollama_url",
    "memory_enabled",
    "wake_ack_phrase",
    "tts_engine",
    "tts_voice",
    "tts_pitch",
    "tts_rate",
    "language",
    "stt_model",
    "silence_ms",
    "weather_city",
)
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_VOICE_ID_RE = re.compile(r"^[a-z]{2,3}-[A-Z]{2}-[A-Za-z0-9]+$")


def _sanitize_signed_unit(value: Any, suffix: str, *, lo: int = -25, hi: int = 25) -> str:
    if value is None:
        return f"+0{suffix}"
    raw = str(value).strip()
    if raw.lower().endswith(suffix.lower()):
        raw = raw[: -len(suffix)].strip()
    try:
        num = max(lo, min(hi, int(raw)))
    except (TypeError, ValueError):
        return f"+0{suffix}"
    return f"{num:+d}{suffix}"


def _sanitize_hz(value: Any) -> str:
    return _sanitize_signed_unit(value, "Hz", lo=-25, hi=25)


def _sanitize_pct(value: Any) -> str:
    return _sanitize_signed_unit(value, "%", lo=-25, hi=25)
_TTS_VOICES: tuple[dict[str, str], ...] = (
    {"id": "tr-TR-EmelNeural", "label": "Emel (Türkçe • Kadın)", "gender": "Female", "group": "native"},
    {"id": "tr-TR-AhmetNeural", "label": "Ahmet (Türkçe • Erkek)", "gender": "Male", "group": "native"},
    {"id": "en-US-AvaMultilingualNeural", "label": "Ava (Çok Dilli • Kadın • Akıcı)", "gender": "Female", "group": "multi"},
    {"id": "en-US-EmmaMultilingualNeural", "label": "Emma (Çok Dilli • Kadın • Yumuşak)", "gender": "Female", "group": "multi"},
    {"id": "pt-BR-ThalitaMultilingualNeural", "label": "Thalita (Çok Dilli • Kadın • Enerjik)", "gender": "Female", "group": "multi"},
    {"id": "en-US-AndrewMultilingualNeural", "label": "Andrew (Çok Dilli • Erkek • Sıcak)", "gender": "Male", "group": "multi"},
    {"id": "en-US-BrianMultilingualNeural", "label": "Brian (Çok Dilli • Erkek • Tok/Derin)", "gender": "Male", "group": "multi"},
    {"id": "en-AU-WilliamMultilingualNeural", "label": "William (Çok Dilli • Erkek • Dinamik)", "gender": "Male", "group": "multi"},
    {"id": "it-IT-GiuseppeMultilingualNeural", "label": "Giuseppe (Çok Dilli • Erkek • Karakteristik)", "gender": "Male", "group": "multi"},
    {"id": "ko-KR-HyunsuMultilingualNeural", "label": "Hyunsu (Çok Dilli • Erkek • Sakin)", "gender": "Male", "group": "multi"},
)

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
            if path == "/api/brain_settings":
                cfg_dir = get_config_dir()
                raw = read_brain_config()
                key_val = str(raw.get("gemini_api_key") or os.environ.get("GEMINI_API_KEY") or "").strip()
                groq_val = str(raw.get("groq_api_key") or os.environ.get("GROQ_API_KEY") or "").strip()
                self._send_json(
                    200,
                    {
                        "provider": str(raw.get("provider") or "ollama"),
                        "groq_model": str(raw.get("groq_model") or "qwen/qwen3.8-27b"),
                        "gemini_model": str(raw.get("gemini_model") or "gemini-3.5-flash-lite"),
                        "gemini_smart_model": str(raw.get("gemini_smart_model") or "gemini-3.5-flash"),
                        "gemini_hybrid_routing": bool(raw.get("gemini_hybrid_routing", True)),
                        "ollama_model": str(raw.get("ollama_model") or "qwen2.5:7b"),
                        "ollama_url": str(raw.get("ollama_url") or "http://127.0.0.1:11434"),
                        "memory_enabled": bool(raw.get("memory_enabled", True)),
                        "wake_ack_phrase": str(raw.get("wake_ack_phrase") or "Efendim?"),
                        "tts_engine": str(raw.get("tts_engine") or "edge"),
                        "tts_voice": str(raw.get("tts_voice") or "tr-TR-EmelNeural"),
                        "tts_pitch": _sanitize_hz(raw.get("tts_pitch")),
                        "tts_rate": _sanitize_pct(raw.get("tts_rate")),
                        "language": str(raw.get("language") or "tr"),
                        "stt_model": str(raw.get("stt_model") or "large-v3-turbo"),
                        "silence_ms": int(raw.get("silence_ms") or 850),
                        "weather_city": str(raw.get("weather_city") or "İstanbul"),
                        "gemini_key_configured": bool(key_val),
                        "gemini_key_length": len(key_val),
                        "groq_key_configured": bool(groq_val),
                        "groq_key_length": len(groq_val),
                        "google_credentials_present": (cfg_dir / "google_credentials.json").is_file(),
                        "google_token_present": (cfg_dir / "google_token.json").is_file(),
                    },
                )
                return
            if path == "/api/voices":
                self._send_json(200, {"voices": list(_TTS_VOICES)})
                return
            if path == "/api/weather":
                qs = urllib.parse.parse_qs(parsed.query)
                raw_cfg = read_brain_config()
                city = (qs.get("city") or [""])[0].strip() or str(raw_cfg.get("weather_city") or "İstanbul")
                force = (qs.get("refresh") or ["0"])[0] in {"1", "true", "yes"}
                data = self._ui.weather.get_weather(city, days=3, force_refresh=force)
                self._send_json(200 if data.get("ok") else 503, data)
                return
            if path == "/api/memory":
                qs = urllib.parse.parse_qs(parsed.query)
                q_str = (qs.get("q") or [""])[0]
                kind_str = (qs.get("kind") or [""])[0]
                try:
                    limit_val = int((qs.get("limit") or ["40"])[0])
                except ValueError:
                    limit_val = 40
                data = query_memories(query=q_str, kind=kind_str, limit=limit_val)
                self._send_json(200, data)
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
            try:
                mark_errors_cleared()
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

        if self.path == "/api/weather/city":
            city = str(body.get("city") or "").strip()
            if not city or len(city) > 60:
                self._send_json(400, {"ok": False, "error": "Geçerli bir şehir adı girin (1-60 karakter)."})
                return
            cfg_path = get_config_dir() / "brain.json"
            existing = read_brain_config()
            existing["weather_city"] = city
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_text(
                json.dumps(existing, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            weather_data = self._ui.weather.get_weather(city, days=3, force_refresh=True)
            self._send_json(200, {"ok": True, "city": city, "weather": weather_data})
            return

        if self.path == "/api/brain_settings":
            cfg_path = get_config_dir() / "brain.json"
            existing = read_brain_config()
            if "provider" in body:
                prov = str(body.get("provider") or "").strip().lower()
                if prov not in {"gemini", "groq", "ollama", "fake"}:
                    self._send_json(400, {"ok": False, "error": "Geçersiz LLM sağlayıcısı"})
                    return
                existing["provider"] = prov
            for field in _BRAIN_ALLOWED_FIELDS:
                if field == "provider" or field not in body:
                    continue
                if field in {"memory_enabled", "gemini_hybrid_routing"}:
                    existing[field] = bool(body[field])
                elif field == "tts_pitch":
                    existing[field] = _sanitize_hz(body[field])
                elif field == "tts_rate":
                    existing[field] = _sanitize_pct(body[field])
                elif field == "silence_ms":
                    try:
                        existing[field] = max(400, min(4000, int(body[field])))
                    except (TypeError, ValueError):
                        pass
                else:
                    existing[field] = str(body[field]).strip()
            new_key = body.get("gemini_api_key")
            if isinstance(new_key, str) and new_key.strip():
                existing["gemini_api_key"] = new_key.strip()
            new_groq_key = body.get("groq_api_key")
            if isinstance(new_groq_key, str) and new_groq_key.strip():
                existing["groq_api_key"] = new_groq_key.strip()
            cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cfg_path.write_text(
                json.dumps(existing, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            restarted = False
            if body.get("restart"):
                threading.Thread(target=self._ui.manager.restart_all, daemon=True).start()
                restarted = True
            self._send_json(
                200,
                {
                    "ok": True,
                    "restarted": restarted,
                    "provider": existing.get("provider", "ollama"),
                    "gemini_model": existing.get("gemini_model", "gemini-3.5-flash"),
                },
            )
            return

        if self.path == "/api/memory/save":
            try:
                item = save_memory(
                    content=str(body.get("content") or ""),
                    kind=str(body.get("kind") or "note"),
                    title=str(body.get("title") or ""),
                    tags=str(body.get("tags") or ""),
                )
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
                return
            self._send_json(200, {"ok": True, "item": item})
            return

        if self.path == "/api/memory/delete":
            try:
                mem_id = int(body.get("id"))
            except (TypeError, ValueError):
                self._send_json(400, {"ok": False, "error": "Geçersiz hafıza ID"})
                return
            deleted = delete_memory(mem_id)
            self._send_json(200, {"ok": True, "deleted": deleted})
            return

        if self.path == "/api/action/core":
            action_name = str(body.get("action") or "").strip()
            if action_name not in _ALLOWED_CORE_ACTIONS:
                self._send_json(400, {"ok": False, "error": f"İzin verilmeyen işlem: {action_name}"})
                return
            params = body.get("params")
            if not isinstance(params, dict):
                params = {}
            core_cfg = read_core_config()
            ws_port = int(core_cfg.get("ws_port") or 8765)
            token = read_core_token() or ""
            code, res = _http_post_json(
                f"http://127.0.0.1:{ws_port}/actions/{action_name}",
                params,
                headers={"X-KhaOS-Token": token},
                timeout_s=8.0,
            )
            self._send_json(code, res)
            return

        if self.path == "/api/action/connect_google":
            cfg_dir = get_config_dir()
            creds_path = cfg_dir / "google_credentials.json"
            if not creds_path.is_file():
                self._send_json(
                    400,
                    {
                        "ok": False,
                        "error": (
                            f"google_credentials.json bulunamadı. Lütfen OAuth masaüstü istemci JSON "
                            f"dosyasını '{creds_path}' konumuna kopyalayın."
                        ),
                    },
                )
                return
            try:
                brain_py = get_venv_python(
                    self._ui.manager.repo_root,
                    "brain",
                    prefer_windowless=False,
                )
                subprocess.Popen(
                    [str(brain_py), "-m", "khaos_brain", "--connect-google"],
                    cwd=str(self._ui.manager.repo_root / "brain"),
                    creationflags=_CREATE_NO_WINDOW,
                )
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
                return
            self._send_json(
                200,
                {
                    "ok": True,
                    "message": "Tarayıcıda Google OAuth yetkilendirme ekranı açılıyor...",
                },
            )
            return

        if self.path == "/api/action/preview_voice":
            voice = str(body.get("voice") or "").strip()
            if not _VOICE_ID_RE.match(voice):
                self._send_json(400, {"ok": False, "error": "Geçersiz ses kimliği"})
                return
            pitch = _sanitize_hz(body.get("pitch"))
            rate = _sanitize_pct(body.get("rate"))
            preview_text = (
                str(body.get("text") or "Merhaba, ben KhaOS. Bu ses tonuyla konuşmamı ister misin?").strip()[:160]
                or "Merhaba, ben KhaOS."
            )
            try:
                brain_py = get_venv_python(
                    self._ui.manager.repo_root,
                    "brain",
                    prefer_windowless=True,
                )
                snippet = (
                    "import asyncio, sys; "
                    "from khaos_brain.audio.tts import EdgeTTS; "
                    "asyncio.run(EdgeTTS(voice=sys.argv[1], pitch=sys.argv[2], rate=sys.argv[3]).say(sys.argv[4]))"
                )
                subprocess.Popen(
                    [str(brain_py), "-c", snippet, voice, pitch, rate, preview_text],
                    cwd=str(self._ui.manager.repo_root / "brain"),
                    creationflags=_CREATE_NO_WINDOW,
                )
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
                return
            self._send_json(200, {"ok": True, "voice": voice, "pitch": pitch, "rate": rate})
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
        weather: WeatherService | None = None,
    ) -> None:
        self.manager = manager
        self.startup_target = startup_target
        self.collector = collector or TelemetryCollector()
        self.ui_dir = ui_dir or resolve_ui_dir()
        self.weather = weather or WeatherService()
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
