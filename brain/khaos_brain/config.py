"""Configuration loading and credential resolution for KhaOS Brain."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


def default_wake_phrases() -> list[str]:
    """Return default initial wake-word phrases requiring 'Hey KhaOS'."""
    return [
        "hey khaos",
        "hey khoas",
        "hey kaos",
        "hey keos",
        "hei khaos",
        "hei khoas",
        "hei kaos",
        "hei keos",
        "hi khaos",
        "hay khaos",
        "ey khaos",
        "ey khoas",
        "ey kaos",
        "ey keos",
        "hey keyos",
        "hey kayos",
        "hey chaos",
        "hey caos",
        "hey kals",
        "hey kaaos",
        "hey klaus",
        "hey kahos",
        "hey kaus",
        "hey kurs",
        "hey kors",
        "hey keoz",
        "heykhaos",
        "heykhoas",
        "heykaos",
        "heykeos",
        "hey k.o.s",
        "hey kos",
    ]


def default_session_wake_phrases() -> list[str]:
    """Return shorter 'KhaOS' wake phrases allowed once a 'Hey KhaOS' session is active."""
    return [
        *default_wake_phrases(),
        "khaos",
        "khoas",
        "kaos",
        "keos",
        "keyos",
        "kayos",
        "chaos",
        "caos",
        "kals",
        "kaaos",
        "kalsu",
        "klaus",
        "kahos",
        "kaus",
        "keoz",
        "k.o.s",
        "kos",
    ]


def get_config_dir() -> Path:
    """Resolve configuration directory, allowing KHAOS_CONFIG_DIR override."""
    override = os.environ.get("KHAOS_CONFIG_DIR")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "KhaOS"
    return Path.home() / ".config" / "KhaOS"


def get_brain_config_path() -> Path:
    """Return path to brain.json."""
    return get_config_dir() / "brain.json"


class BrainSettings(BaseModel):
    """Runtime settings for KhaOS Brain."""

    core_url: str = "ws://127.0.0.1:8765/ws"
    core_token: str | None = None
    provider: Literal["ollama", "gemini", "groq", "fake"] = "ollama"
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b"
    ollama_vision_model: str = "llama3.2-vision"
    groq_model: str = "qwen/qwen3.8-27b"
    groq_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_smart_model: str = "gemini-3.5-flash"
    gemini_hybrid_routing: bool = True
    gemini_thinking_budget: int = 0
    gemini_api_key: str | None = None
    memory_enabled: bool = True
    max_tool_rounds: int = 5
    history_turns: int = 0
    llm_timeout_s: float = 120.0
    stt_model: str = "large-v3-turbo"
    stt_device: str = "cuda"
    stt_compute_type: str = "float16"
    stt_beam_size: int = 5
    stt_command_prompt: str = (
        "WhatsApp'tan mesaj gönder, Google'da ara, araştır, YouTube'da şarkı aç, müziği durdur, "
        "uygulamayı kapat, sekmesini kapat, sesi ayarla, hava nasıl, yarın hava durumu. "
        "WhatsApp, YouTube, Discord, Spotify, Steam, Chrome, Opera, Edge, "
        "VS Code, Visual Studio, Instagram, Twitter, Valorant, Riot, Epic Games, Wikipedia, Google, VLC, Terminal, "
        "Paint, Word, Excel, KhaOS."
    )
    weather_city: str = "İstanbul"
    language: str = "tr"  # "tr" or "auto" for automatic bilingual detection
    wake_mode: Literal["whisper", "openwakeword"] = "whisper"
    wake_phrases: list[str] = Field(default_factory=default_wake_phrases)
    session_wake_phrases: list[str] = Field(default_factory=default_session_wake_phrases)
    wake_silence_ms: int = 850
    wake_ack_phrase: str = "Efendim?"
    wake_word_model: str = "hey_jarvis"
    wake_threshold: float = 0.5
    ptt_hotkey: str = "<ctrl>+<alt>+k"
    tts_engine: Literal["edge", "sapi"] = "edge"
    tts_voice: str = "tr-TR-EmelNeural"
    tts_pitch: str = "+0Hz"
    tts_rate: str = "+0%"
    silence_ms: int = 850
    max_record_s: float = 12.0
    mic_device: int | str | None = None
    bridge_enabled: bool = True
    bridge_host: str = "0.0.0.0"
    bridge_port: int = 8767
    log_level: str = "INFO"


def save_brain_settings(settings: BrainSettings, path: Path | None = None) -> Path:
    """Persist Brain settings to disk as JSON."""
    target = path or get_brain_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(settings.model_dump_json(indent=2), encoding="utf-8")
    return target


def load_brain_settings(path: Path | None = None) -> BrainSettings:
    """Load BrainSettings from brain.json, creating defaults on first run."""
    target = path or get_brain_config_path()
    if not target.exists():
        settings = BrainSettings()
        save_brain_settings(settings, target)
        return settings

    raw = json.loads(target.read_text(encoding="utf-8-sig"))
    return BrainSettings.model_validate(raw)


def resolve_core_token(settings: BrainSettings) -> str:
    """Resolve KhaOS Core token from env, Brain settings, or sibling config.json."""
    env_token = os.environ.get("KHAOS_TOKEN")
    if env_token:
        return env_token

    if settings.core_token:
        return settings.core_token

    core_cfg = get_config_dir() / "config.json"
    if core_cfg.exists():
        try:
            raw = json.loads(core_cfg.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Failed to read Core config at {core_cfg}: {exc}") from exc
        token = raw.get("token")
        if isinstance(token, str) and token:
            return token

    raise RuntimeError(
        "KhaOS Core auth token not found. Set KHAOS_TOKEN, configure 'core_token' in "
        f"{get_brain_config_path()}, or run khaos-core once to generate {core_cfg}."
    )


def resolve_gemini_key(settings: BrainSettings) -> str | None:
    """Resolve Gemini API key from environment variable or Brain settings."""
    return os.environ.get("GEMINI_API_KEY") or settings.gemini_api_key


def resolve_groq_key(settings: BrainSettings) -> str | None:
    """Resolve Groq API key from environment variable or Brain settings."""
    return os.environ.get("GROQ_API_KEY") or settings.groq_api_key
