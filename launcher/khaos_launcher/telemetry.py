"""Hardware, network, service, and structured error/log telemetry for KhaOS Control Center."""

from __future__ import annotations

import functools
import json
import os
import platform
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import psutil

from khaos_launcher.manager import ServiceManager
from khaos_launcher.memory_bridge import count_memories
from khaos_launcher.paths import (
    get_config_dir,
    get_logs_dir,
    read_brain_bridge_port,
    read_brain_llm_config,
    read_core_token,
)
from khaos_launcher.startup import is_startup_enabled

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:,\d+)?|\d{2}:\d{2}:\d{2})\s*")


@functools.lru_cache(maxsize=1)
def get_cpu_brand() -> str:
    """Return human-readable CPU model name."""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "ProcessorNameString")
                if isinstance(val, str) and val.strip():
                    return re.sub(r"\s+", " ", val.strip())
        except OSError:
            pass
    return platform.processor() or "Windows CPU"


def get_lan_ip() -> str:
    """Detect local LAN IPv4 address via non-connecting UDP socket."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.3)
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            if ip:
                return str(ip)
    except OSError:
        pass
    return "127.0.0.1"


def read_core_config() -> dict[str, Any]:
    """Read Core config.json safely."""
    cfg_path = get_config_dir() / "config.json"
    if not cfg_path.exists():
        return {}
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def read_brain_config() -> dict[str, Any]:
    """Read Brain brain.json safely."""
    cfg_path = get_config_dir() / "brain.json"
    if not cfg_path.exists():
        return {}
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _mask_token(token: str) -> str:
    if not token:
        return "Yok"
    if len(token) <= 8:
        return "*" * len(token)
    return f"{token[:4]}••••{token[-4:]}"


def query_gpu_stats() -> dict[str, Any]:
    """Query NVIDIA GPU telemetry via nvidia-smi if available."""
    fallback = {
        "available": False,
        "name": "GPU Algılanmadı",
        "util_percent": 0.0,
        "temp_c": 0.0,
        "clock_mhz": 0,
        "vram_used_mb": 0,
        "vram_total_mb": 0,
    }
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,utilization.gpu,temperature.gpu,clocks.gr,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=1.5,
            creationflags=_CREATE_NO_WINDOW,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return fallback
        line = proc.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 6:
            return fallback
        return {
            "available": True,
            "name": parts[0],
            "util_percent": round(float(parts[1]), 1),
            "temp_c": round(float(parts[2]), 1),
            "clock_mhz": int(float(parts[3])),
            "vram_used_mb": int(float(parts[4])),
            "vram_total_mb": int(float(parts[5])),
        }
    except Exception:
        return fallback


def _http_get_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout_s: float = 0.75,
) -> dict[str, Any] | None:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            if not (200 <= resp.status < 300):
                return None
            data = json.loads(resp.read().decode("utf-8"))
            return data if isinstance(data, dict) else None
    except Exception:
        return None


def classify_structured_log_line(line: str, source: str) -> str:
    """Classify log line severity/kind for Control Center filtering."""
    lower = line.replace("İ", "i").replace("I", "ı").lower()
    if (
        source == "errors.log"
        or "[error]" in lower
        or "| error" in lower
        or "traceback (most recent call last)" in lower
        or "attributeerror:" in lower
        or "runtimeerror:" in lower
        or "valueerror:" in lower
        or "işlem başarısız oldu:" in lower
    ):
        return "ERROR"
    if "[warning]" in lower or "| warning" in lower:
        return "WARNING"
    if "🎤 sen:" in lower or line.startswith("🎤"):
        return "USER"
    if "🤖 khaos:" in lower or line.startswith("🤖"):
        return "BOT"
    if "⚡" in line:
        return "WAKE"
    return "INFO"


def _is_traceback_noise(raw_line: str, stripped: str) -> bool:
    """Return True for stacktrace continuation lines that should not inflate error_count."""
    if raw_line.startswith((" ", "\t")):
        return True
    if stripped == "Traceback (most recent call last):":
        return True
    if re.match(r"^[\^~]+$", stripped):
        return True
    return False


def _read_cleared_offsets(root: Path) -> dict[str, int]:
    marker = root / ".errors_cleared.json"
    if not marker.exists():
        return {}
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        return {str(k): int(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except Exception:
        return {}


def mark_errors_cleared(logs_dir: Path | None = None) -> None:
    """Truncate errors.log and record current byte offsets of other logs so stale errors hide."""
    root = logs_dir or get_logs_dir()
    root.mkdir(parents=True, exist_ok=True)
    (root / "errors.log").write_text("", encoding="utf-8")
    offsets: dict[str, int] = {}
    for name in ("brain.log", "core.log", "launcher.log"):
        p = root / name
        if p.exists():
            try:
                offsets[name] = p.stat().st_size
            except OSError:
                pass
    (root / ".errors_cleared.json").write_text(json.dumps(offsets), encoding="utf-8")


def _tail_lines_with_flag(
    path: Path,
    *,
    cleared_offset: int = 0,
    max_lines: int = 160,
    max_bytes: int = 96_000,
) -> list[tuple[str, bool]]:
    """Return (raw_line, is_after_clear) pairs from tail of log file."""
    if not path.exists():
        return []
    try:
        size = path.stat().st_size
        effective_clear = cleared_offset if cleared_offset <= size else 0
        start_pos = max(0, size - max_bytes)
        with path.open("rb") as fh:
            if start_pos > 0:
                fh.seek(start_pos, os.SEEK_SET)
            raw_bytes = fh.read()
        pos = start_pos
        out: list[tuple[str, bool]] = []
        for raw_b in raw_bytes.splitlines(keepends=True):
            line_end = pos + len(raw_b)
            pos = line_end
            decoded = raw_b.decode("utf-8", errors="replace").rstrip("\r\n")
            out.append((decoded, line_end > effective_clear))
        return out[-max_lines:]
    except OSError:
        return []


def parse_log_entries(limit: int = 240, *, logs_dir: Path | None = None) -> dict[str, Any]:
    """Read structured log & error entries from KhaOS logs directory."""
    root = logs_dir or get_logs_dir()
    sources = ("errors.log", "brain.log", "core.log", "launcher.log")
    cleared_offsets = _read_cleared_offsets(root)
    entries: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    idx = 0

    for filename in sources:
        tailed = _tail_lines_with_flag(
            root / filename,
            cleared_offset=cleared_offsets.get(filename, 0),
            max_lines=140,
        )
        in_tb = False
        had_err_header = False
        for raw_line, after_clear in tailed:
            text = raw_line.strip()
            if not text:
                continue
            if text == "Traceback (most recent call last):":
                in_tb = True
                continue
            if in_tb:
                if raw_line.startswith((" ", "\t")) or re.match(r"^[\^~]+$", text):
                    continue
                in_tb = False
                if had_err_header and re.match(r"^[A-Za-z_][A-Za-z0-9_.]*Error:|^[A-Za-z_][A-Za-z0-9_.]*Exception:", text):
                    had_err_header = False
                    continue
            is_tb = _is_traceback_noise(raw_line, text)
            level = classify_structured_log_line(text, filename)
            if level == "ERROR" and not is_tb:
                had_err_header = True
            ts_match = _TS_RE.match(text)
            ts_str = ts_match.group(1) if ts_match else ""
            idx += 1
            entry = {
                "id": idx,
                "source": filename,
                "level": level,
                "ts": ts_str,
                "text": text,
            }
            if filename == "errors.log":
                if not is_tb:
                    errors.append(entry)
            else:
                if not is_tb:
                    entries.append(entry)
                    if level == "ERROR" and after_clear:
                        errors.append(entry)

    # Deduplicate error entries if errors.log mirrors brain/core errors closely while keeping recent order
    dedup_errors: list[dict[str, Any]] = []
    seen_texts: set[str] = set()
    for err in errors:
        norm = err["text"]
        if norm in seen_texts:
            continue
        seen_texts.add(norm)
        dedup_errors.append(err)

    entries.sort(key=lambda item: (item["ts"], item["id"]))
    dedup_errors.sort(key=lambda item: (item["ts"], item["id"]))
    return {
        "entries": entries[-limit:],
        "errors": dedup_errors[-100:],
        "error_count": len(dedup_errors),
    }


def _read_hardware_stats(gpu_cache: dict[str, Any]) -> dict[str, Any]:
    cpu_percent = round(psutil.cpu_percent(interval=None), 1)
    freq = psutil.cpu_freq()
    cpu_freq_mhz = int(freq.current) if freq else 0
    mem = psutil.virtual_memory()
    disk_root = Path.home().anchor or "C:\\"
    disk = psutil.disk_usage(disk_root)
    battery = psutil.sensors_battery()

    return {
        "cpu_name": get_cpu_brand(),
        "cpu_percent": cpu_percent,
        "cpu_freq_mhz": cpu_freq_mhz,
        "ram_percent": round(float(mem.percent), 1),
        "ram_used_gb": round(mem.used / (1024**3), 1),
        "ram_total_gb": round(mem.total / (1024**3), 1),
        "disk_percent": round(float(disk.percent), 1),
        "disk_used_gb": round(disk.used / (1024**3), 0),
        "disk_total_gb": round(disk.total / (1024**3), 0),
        "battery_percent": int(round(battery.percent)) if battery else None,
        "battery_plugged": bool(battery.power_plugged) if battery else None,
        "gpu": gpu_cache,
    }


class TelemetryCollector:
    """Caches hardware, network, service, and voice telemetry for fast UI polling."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_gpu_ts = 0.0
        self._gpu_cache: dict[str, Any] = {
            "available": False,
            "name": "Algılanıyor...",
            "util_percent": 0.0,
            "temp_c": 0.0,
            "clock_mhz": 0,
            "vram_used_mb": 0,
            "vram_total_mb": 0,
        }
        self._last_lan_ts = 0.0
        self._lan_ip = "127.0.0.1"
        psutil.cpu_percent(interval=None)

    def _get_gpu_cached(self) -> dict[str, Any]:
        now = time.monotonic()
        if (now - self._last_gpu_ts) >= 2.0:
            self._gpu_cache = query_gpu_stats()
            self._last_gpu_ts = now
        return dict(self._gpu_cache)

    def _get_lan_ip_cached(self) -> str:
        now = time.monotonic()
        if (now - self._last_lan_ts) >= 15.0:
            self._lan_ip = get_lan_ip()
            self._last_lan_ts = now
        return self._lan_ip

    def _probe_services(self) -> tuple[dict[str, Any], dict[str, Any]]:
        token = read_core_token() or ""
        headers = {"X-KhaOS-Token": token} if token else {}
        core_cfg = read_core_config()
        ws_port = int(core_cfg.get("ws_port") or 8765)
        bridge_port = read_brain_bridge_port()
        provider, ollama_url, active_model = read_brain_llm_config()

        core_status = _http_get_json(f"http://127.0.0.1:{ws_port}/status", headers=headers)
        brain_status = _http_get_json(f"http://127.0.0.1:{bridge_port}/status", headers=headers)
        if provider == "ollama":
            ollama_ps = _http_get_json(f"{ollama_url}/api/ps", timeout_s=0.5)
            ollama_tags = (
                ollama_ps
                if ollama_ps is not None
                else _http_get_json(f"{ollama_url}/api/tags", timeout_s=0.5)
            )
            loaded_models = list((ollama_ps or {}).get("models") or [])
        else:
            ollama_tags = None
            loaded_models = []

        clients = list(core_status.get("clients") or []) if core_status else []
        phone_clients = [c for c in clients if str(c.get("client", "")).startswith("pulse")]
        brain_clients = [c for c in clients if c.get("client") == "brain"]

        services = {
            "core_online": core_status is not None,
            "core_actions": int(core_status.get("actions_count") or 0) if core_status else 0,
            "core_contacts": int(core_status.get("contacts_count") or len(core_cfg.get("contacts") or {}))
            if core_status
            else len(core_cfg.get("contacts") or {}),
            "brain_online": brain_status is not None,
            "ollama_online": ollama_tags is not None,
            "ollama_vram_loaded": len(loaded_models) > 0,
            "ollama_model": active_model,
            "llm_provider": provider,
            "llm_model": active_model,
            "memory_count": count_memories(),
            "clients": clients,
            "phone_connected": len(phone_clients) > 0,
            "phone_ip": phone_clients[0].get("ip", "") if phone_clients else "",
            "brain_connected": len(brain_clients) > 0,
        }
        voice = (
            {
                "phase": brain_status.get("phase", "idle"),
                "detail": brain_status.get("detail", ""),
                "audio_level": float(brain_status.get("audio_level") or 0.0),
                "pending_confirmation": brain_status.get("pending_confirmation"),
                "last_user_text": brain_status.get("last_user_text", ""),
                "last_reply_text": brain_status.get("last_reply_text", ""),
                "last_error": brain_status.get("last_error", ""),
                "stt_device": brain_status.get("stt_device", ""),
                "model": brain_status.get("model", active_model),
                "events": list(brain_status.get("events") or []),
                "errors": list(brain_status.get("errors") or []),
            }
            if brain_status is not None
            else {
                "phase": "idle",
                "detail": "Brain bekleniyor...",
                "audio_level": 0.0,
                "pending_confirmation": None,
                "last_user_text": "",
                "last_reply_text": "",
                "last_error": "",
                "stt_device": "",
                "model": active_model,
                "events": [],
                "errors": [],
            }
        )
        return services, voice

    def get_voice_fast(self, manager: ServiceManager) -> dict[str, Any]:
        """Ultra-fast poll endpoint (~200ms cadence) for 60 FPS voice orb reactivity."""
        token = read_core_token() or ""
        bridge_port = read_brain_bridge_port()
        brain_status = _http_get_json(
            f"http://127.0.0.1:{bridge_port}/status",
            headers={"X-KhaOS-Token": token} if token else {},
            timeout_s=0.4,
        )
        if brain_status is None:
            return {
                "service_state": manager.state,
                "phase": "stopped" if manager.state == "stopped" else "idle",
                "detail": "Oyun Modu (GPU Boş)" if manager.state == "stopped" else "Başlatılıyor...",
                "audio_level": 0.0,
                "pending_confirmation": None,
                "last_user_text": "",
                "last_reply_text": "",
                "last_error": manager.last_error or "",
                "events": [],
                "errors": [],
            }
        return {
            "service_state": manager.state,
            **brain_status,
        }

    def get_snapshot(self, manager: ServiceManager) -> dict[str, Any]:
        """Collect complete Control Center telemetry snapshot."""
        with self._lock:
            gpu = self._get_gpu_cached()
            lan_ip = self._get_lan_ip_cached()

        core_cfg = read_core_config()
        token = read_core_token() or ""
        services, voice = self._probe_services()
        if manager.state == "stopped":
            voice["phase"] = "stopped"
            voice["detail"] = "Oyun Modu • GPU VRAM Boş"
        logs_summary = parse_log_entries(limit=60)

        return {
            "service_state": manager.state,
            "last_error": manager.last_error,
            "startup_enabled": is_startup_enabled(),
            "hardware": _read_hardware_stats(gpu),
            "network": {
                "lan_ip": lan_ip,
                "core_port": int(core_cfg.get("ws_port") or 8765),
                "udp_port": int(core_cfg.get("udp_port") or 8766),
                "brain_port": read_brain_bridge_port(),
                "token_masked": _mask_token(token),
            },
            "services": services,
            "voice": voice,
            "log_error_count": logs_summary["error_count"],
        }
