"""Shared pytest fixtures for KhaOS Core tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from khaos_core.actions import ActionRegistry, build_registry
from khaos_core.actions.context import ActionContext, create_fake_context
from khaos_core.config import Settings, load_settings


@pytest.fixture
def tmp_config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate config.json to a temporary directory for each test."""
    monkeypatch.setenv("KHAOS_CONFIG_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def settings(tmp_config_dir: Path) -> Settings:
    """Load fresh Settings persisted inside tmp_config_dir."""
    return load_settings()


@pytest.fixture
def fake_ctx(settings: Settings) -> ActionContext:
    """Create an ActionContext backed exclusively by fake backends."""
    return create_fake_context(settings)


@pytest.fixture
def registry() -> ActionRegistry:
    """Return a fully populated ActionRegistry."""
    return build_registry()
