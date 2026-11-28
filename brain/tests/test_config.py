"""Tests for BrainSettings persistence and Core token resolution priority."""

from __future__ import annotations

import json

import pytest

from khaos_brain.config import (
    BrainSettings,
    get_brain_config_path,
    load_brain_settings,
    resolve_core_token,
)


def test_load_brain_settings_creates_default_file(tmp_config_dir) -> None:
    cfg_path = get_brain_config_path()
    assert not cfg_path.exists()

    settings = load_brain_settings()
    assert cfg_path.exists()
    assert settings.provider == "ollama"
    assert settings.ollama_model == "qwen2.5:7b"

    reloaded = load_brain_settings()
    assert reloaded == settings


def test_resolve_core_token_priority(tmp_config_dir, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KHAOS_TOKEN", raising=False)
    settings = BrainSettings(core_token=None)

    with pytest.raises(RuntimeError, match="auth token not found"):
        resolve_core_token(settings)

    # 3rd priority: config.json["token"]
    core_cfg = tmp_config_dir / "config.json"
    core_cfg.write_text(json.dumps({"token": "from-core-json"}), encoding="utf-8")
    assert resolve_core_token(settings) == "from-core-json"

    # 2nd priority: settings.core_token
    settings.core_token = "from-brain-settings"
    assert resolve_core_token(settings) == "from-brain-settings"

    # 1st priority: KHAOS_TOKEN env
    monkeypatch.setenv("KHAOS_TOKEN", "from-env")
    assert resolve_core_token(settings) == "from-env"


def test_load_brain_settings_handles_utf8_bom(tmp_config_dir) -> None:
    cfg_path = get_brain_config_path()
    payload = json.dumps({"wake_mode": "whisper", "llm_timeout_s": 120.0})
    cfg_path.write_bytes(b"\xef\xbb\xbf" + payload.encode("utf-8"))

    settings = load_brain_settings()
    assert settings.wake_mode == "whisper"
    assert settings.llm_timeout_s == 120.0
