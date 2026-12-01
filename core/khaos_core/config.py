"""Configuration loading and persistence for KhaOS Core."""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

from pydantic import BaseModel, Field


class AppAlias(BaseModel):
    """Allowed application alias definition for safe launching and closing."""

    launch: str
    process: str


def default_app_aliases() -> dict[str, AppAlias]:
    """Return built-in safe application aliases for Windows."""
    return {
        "notepad": AppAlias(launch="notepad.exe", process="notepad.exe"),
        "explorer": AppAlias(launch="explorer.exe", process="explorer.exe"),
        "calculator": AppAlias(launch="calc.exe", process="calc.exe"),
        "vscode": AppAlias(launch="code", process="Code.exe"),
        "chrome": AppAlias(launch="chrome", process="chrome.exe"),
        "spotify": AppAlias(launch="spotify:", process="Spotify.exe"),
        "youtube": AppAlias(launch="https://www.youtube.com", process="chrome.exe"),
        "discord": AppAlias(launch="discord:", process="Discord.exe"),
        "whatsapp": AppAlias(launch="whatsapp:", process="WhatsApp.exe"),
        "steam": AppAlias(launch="steam:", process="steam.exe"),
        "epic": AppAlias(launch="com.epicgames.launcher:", process="EpicGamesLauncher.exe"),
        "edge": AppAlias(launch="msedge", process="msedge.exe"),
        "opera": AppAlias(launch="opera", process="opera.exe"),
        "vlc": AppAlias(launch="vlc", process="vlc.exe"),
        "terminal": AppAlias(launch="wt.exe", process="WindowsTerminal.exe"),
        "paint": AppAlias(launch="mspaint.exe", process="mspaint.exe"),
        "word": AppAlias(launch="winword", process="WINWORD.EXE"),
        "excel": AppAlias(launch="excel", process="EXCEL.EXE"),
    }


class Settings(BaseModel):
    """Runtime settings for KhaOS Core."""

    host: str = "127.0.0.1"
    ws_port: int = 8765
    udp_port: int = 8766
    token: str = Field(default_factory=lambda: secrets.token_urlsafe(24))
    app_aliases: dict[str, AppAlias] = Field(default_factory=default_app_aliases)
    contacts: dict[str, str] = Field(default_factory=dict)
    log_level: str = "INFO"


def get_config_dir() -> Path:
    """Resolve configuration directory, allowing KHAOS_CONFIG_DIR override."""
    override = os.environ.get("KHAOS_CONFIG_DIR")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "KhaOS"
    return Path.home() / ".config" / "KhaOS"


def get_config_path() -> Path:
    """Return path to config.json."""
    return get_config_dir() / "config.json"


def save_settings(settings: Settings, path: Path | None = None) -> Path:
    """Persist settings to disk as JSON."""
    target = path or get_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
    return target


def load_settings(path: Path | None = None) -> Settings:
    """Load settings from config.json, creating defaults on first run."""
    target = path or get_config_path()
    if not target.exists():
        settings = Settings()
        save_settings(settings, target)
        return settings

    raw = json.loads(target.read_text(encoding="utf-8-sig"))
    needs_save = not raw.get("token")
    settings = Settings.model_validate(raw)
    if needs_save:
        save_settings(settings, target)
    return settings


def mask_token(token: str) -> str:
    """Mask an authentication token for safe console display."""
    if len(token) <= 8:
        return "*" * len(token)
    return f"{token[:4]}...{token[-4:]}"
