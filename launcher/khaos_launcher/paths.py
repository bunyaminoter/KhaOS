"""Path and configuration resolution helpers for KhaOS Launcher."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path


def get_config_dir() -> Path:
    """Resolve KhaOS config directory, honoring KHAOS_CONFIG_DIR override."""
    override = os.environ.get("KHAOS_CONFIG_DIR")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "KhaOS"
    return Path.home() / ".config" / "KhaOS"


def get_launcher_config_path() -> Path:
    """Return path to launcher.json."""
    return get_config_dir() / "launcher.json"


def get_logs_dir() -> Path:
    """Return directory where background service logs are stored."""
    logs_dir = get_config_dir() / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    return logs_dir


def save_launcher_repo_root(repo_root: Path, path: Path | None = None) -> Path:
    """Persist repo_root to launcher.json so Desktop/standalone EXEs find the venvs."""
    target = path or get_launcher_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {"repo_root": str(repo_root.resolve())}
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return target


def _is_repo_root(candidate: Path) -> bool:
    return (candidate / "core").is_dir() and (candidate / "brain").is_dir()


def resolve_repo_root() -> Path:
    """Locate KhaOS monorepo root from env, launcher.json, or ancestor directories."""
    env_root = os.environ.get("KHAOS_ROOT")
    if env_root:
        candidate = Path(env_root).expanduser().resolve()
        if _is_repo_root(candidate):
            return candidate

    cfg_path = get_launcher_config_path()
    if cfg_path.exists():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            cfg_root = raw.get("repo_root")
            if isinstance(cfg_root, str) and cfg_root:
                candidate = Path(cfg_root).expanduser().resolve()
                if _is_repo_root(candidate):
                    return candidate
        except (OSError, json.JSONDecodeError):
            pass

    search_anchors = [Path(__file__).resolve(), Path.cwd().resolve()]
    if getattr(sys, "frozen", False):
        search_anchors.insert(0, Path(sys.executable).resolve())

    for anchor in search_anchors:
        for parent in [anchor, *anchor.parents]:
            if _is_repo_root(parent):
                return parent

    raise RuntimeError(
        "KhaOS repo root not found. Set KHAOS_ROOT or configure 'repo_root' in "
        f"{cfg_path}."
    )


def get_venv_python(repo_root: Path, component: str, *, prefer_windowless: bool = True) -> Path:
    """Return pythonw.exe (or python.exe) inside <repo_root>/<component>/.venv."""
    scripts_dir = repo_root / component / ".venv" / "Scripts"
    candidates = ["pythonw.exe", "python.exe"] if prefer_windowless else ["python.exe", "pythonw.exe"]
    for name in candidates:
        exe = scripts_dir / name
        if exe.exists():
            return exe
    raise FileNotFoundError(f"Python venv executable not found in {scripts_dir}")


def find_ollama_exe() -> Path | None:
    """Locate ollama.exe from PATH or standard per-user installation path."""
    found = shutil.which("ollama")
    if found:
        return Path(found)
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidate = Path(local_app) / "Programs" / "Ollama" / "ollama.exe"
        if candidate.exists():
            return candidate
    return None


def read_brain_llm_config() -> tuple[str, str, str]:
    """Read (provider, ollama_url, active_model) from brain.json, falling back to defaults."""
    brain_cfg = get_config_dir() / "brain.json"
    default_provider = "ollama"
    default_url = "http://127.0.0.1:11434"
    default_ollama_model = "qwen2.5:7b"
    default_gemini_model = "gemini-3.5-flash"
    default_groq_model = "llama-3.3-70b-versatile"
    if not brain_cfg.exists():
        return default_provider, default_url, default_ollama_model
    try:
        raw = json.loads(brain_cfg.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default_provider, default_url, default_ollama_model
    provider = str(raw.get("provider") or default_provider).strip().lower()
    url = str(raw.get("ollama_url") or default_url).rstrip("/")
    if provider == "gemini":
        active_model = str(raw.get("gemini_model") or default_gemini_model)
    elif provider == "groq":
        active_model = str(raw.get("groq_model") or default_groq_model)
    else:
        active_model = str(raw.get("ollama_model") or default_ollama_model)
    return provider, url, active_model


def read_brain_ollama_config() -> tuple[str, str]:
    """Read (ollama_url, ollama_model) from brain.json, falling back to defaults."""
    brain_cfg = get_config_dir() / "brain.json"
    default_url = "http://127.0.0.1:11434"
    default_model = "qwen2.5:7b"
    if not brain_cfg.exists():
        return default_url, default_model
    try:
        raw = json.loads(brain_cfg.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return default_url, default_model
    url = str(raw.get("ollama_url") or default_url).rstrip("/")
    model = str(raw.get("ollama_model") or default_model)
    return url, model


def read_core_health_url() -> str:
    """Resolve KhaOS Core /health URL from brain.json core_url or default."""
    brain_cfg = get_config_dir() / "brain.json"
    default_health = "http://127.0.0.1:8765/health"
    if not brain_cfg.exists():
        return default_health
    try:
        raw = json.loads(brain_cfg.read_text(encoding="utf-8-sig"))
        ws_url = str(raw.get("core_url") or "")
    except (OSError, json.JSONDecodeError):
        return default_health
    if ws_url.startswith("ws://"):
        base = ws_url[5:].split("/", 1)[0]
        return f"http://{base}/health"
    if ws_url.startswith("wss://"):
        base = ws_url[6:].split("/", 1)[0]
        return f"https://{base}/health"
    return default_health


def read_brain_bridge_port() -> int:
    """Read local Brain HTTP bridge port from brain.json, defaulting to 8767."""
    brain_cfg = get_config_dir() / "brain.json"
    if not brain_cfg.exists():
        return 8767
    try:
        raw = json.loads(brain_cfg.read_text(encoding="utf-8-sig"))
        return int(raw.get("bridge_port") or 8767)
    except (OSError, json.JSONDecodeError, ValueError):
        return 8767


def read_core_token() -> str | None:
    """Read Core auth token from env, brain.json, or config.json."""
    env_tok = os.environ.get("KHAOS_TOKEN")
    if env_tok:
        return env_tok
    for filename, key in (("brain.json", "core_token"), ("config.json", "token")):
        cfg = get_config_dir() / filename
        if cfg.exists():
            try:
                raw = json.loads(cfg.read_text(encoding="utf-8-sig"))
                val = raw.get(key)
                if isinstance(val, str) and val:
                    return val
            except (OSError, json.JSONDecodeError):
                continue
    return None
