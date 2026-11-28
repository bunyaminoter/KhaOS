"""Action package initialization and default registry builder."""

from __future__ import annotations

from khaos_core.actions import (
    apps,
    clipboard,
    keyboard,
    media,
    mouse,
    system,
    volume,
    web,
    whatsapp,
    window,
)
from khaos_core.actions.registry import ActionRegistry


def build_registry() -> ActionRegistry:
    """Create and populate the default KhaOS ActionRegistry."""
    registry = ActionRegistry()
    for module in (media, volume, mouse, keyboard, apps, system, web, window, clipboard, whatsapp):
        registry.register_module(module)
    return registry


__all__ = ["ActionRegistry", "build_registry"]
