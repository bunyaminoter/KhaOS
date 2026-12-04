"""Shared pytest fixtures for KhaOS Brain tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest


@pytest.fixture(autouse=True)
def _isolate_default_config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep tests from writing memory.db or tokens to the user's live %APPDATA%\\KhaOS dir."""
    monkeypatch.setenv("KHAOS_CONFIG_DIR", str(tmp_path / "khaos_test_cfg"))


@pytest.fixture
def tmp_config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate KHAOS_CONFIG_DIR to a temporary directory for each test."""
    monkeypatch.setenv("KHAOS_CONFIG_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def sample_schemas() -> list[dict[str, Any]]:
    """Representative subset of KhaOS Core action schemas."""
    return [
        {
            "name": "volume.set",
            "description": "Set master system volume level (0-100).",
            "dangerous": False,
            "params_schema": {
                "additionalProperties": False,
                "properties": {
                    "level": {
                        "description": "Target volume percentage (0-100).",
                        "maximum": 100,
                        "minimum": 0,
                        "title": "Level",
                        "type": "integer",
                    }
                },
                "required": ["level"],
                "title": "VolumeSetParams",
                "type": "object",
            },
        },
        {
            "name": "volume.mute",
            "description": "Mute, unmute, or toggle system audio.",
            "dangerous": False,
            "params_schema": {
                "additionalProperties": False,
                "properties": {
                    "state": {
                        "anyOf": [{"type": "boolean"}, {"type": "null"}],
                        "default": None,
                        "description": "True to mute, False to unmute, or null to toggle.",
                        "title": "State",
                    }
                },
                "title": "VolumeMuteParams",
                "type": "object",
            },
        },
        {
            "name": "mouse.click",
            "description": "Click a mouse button.",
            "dangerous": False,
            "params_schema": {
                "additionalProperties": False,
                "properties": {
                    "button": {
                        "default": "left",
                        "description": "Mouse button to click.",
                        "enum": ["left", "right", "middle"],
                        "title": "Button",
                        "type": "string",
                    },
                    "double": {
                        "default": False,
                        "description": "Whether to double-click.",
                        "title": "Double",
                        "type": "boolean",
                    },
                },
                "title": "MouseClickParams",
                "type": "object",
            },
        },
        {
            "name": "system.stats",
            "description": "Get CPU, memory, and battery statistics.",
            "dangerous": False,
            "params_schema": {
                "additionalProperties": False,
                "properties": {},
                "title": "EmptyParams",
                "type": "object",
            },
        },
        {
            "name": "system.shutdown",
            "description": "Schedule a Windows system shutdown.",
            "dangerous": True,
            "params_schema": {
                "additionalProperties": False,
                "properties": {
                    "delay_s": {
                        "default": 60,
                        "description": "Shutdown delay in seconds.",
                        "maximum": 86400,
                        "minimum": 0,
                        "title": "Delay S",
                        "type": "integer",
                    },
                    "confirm": {
                        "default": False,
                        "description": "Must be true to schedule shutdown.",
                        "title": "Confirm",
                        "type": "boolean",
                    },
                },
                "title": "ShutdownParams",
                "type": "object",
            },
        },
        {
            "name": "apps.close",
            "description": "Close a whitelisted application.",
            "dangerous": True,
            "params_schema": {
                "additionalProperties": False,
                "properties": {
                    "name": {
                        "description": "Whitelisted application alias name.",
                        "minLength": 1,
                        "title": "Name",
                        "type": "string",
                    },
                    "confirm": {
                        "default": False,
                        "description": "Must be true to terminate processes.",
                        "title": "Confirm",
                        "type": "boolean",
                    },
                },
                "required": ["name", "confirm"],
                "title": "AppCloseParams",
                "type": "object",
            },
        },
    ]
