"""Keyboard input actions."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionParams, action


class TypeTextParams(ActionParams):
    """Parameters for keyboard.type_text."""

    text: str = Field(
        min_length=1,
        max_length=500,
        description="Text to type (max 500 characters).",
    )


class PressKeyParams(ActionParams):
    """Parameters for keyboard.press."""

    key: str = Field(min_length=1, description="Key name or single character to press.")


class HotkeyParams(ActionParams):
    """Parameters for keyboard.hotkey."""

    keys: list[str] = Field(
        min_length=1,
        max_length=6,
        description="List of keys to press simultaneously, e.g. ['ctrl', 'shift', 'esc'].",
    )


@action("keyboard.type_text", "Type a short string via virtual keyboard.", TypeTextParams)
def keyboard_type_text(ctx: ActionContext, params: TypeTextParams) -> dict[str, Any]:
    ctx.input.type_text(params.text)
    return {"length": len(params.text)}


@action("keyboard.press", "Press and release a single key.", PressKeyParams)
def keyboard_press(ctx: ActionContext, params: PressKeyParams) -> dict[str, Any]:
    ctx.input.press(params.key)
    return {"key": params.key}


@action("keyboard.hotkey", "Press a combination of keys together.", HotkeyParams)
def keyboard_hotkey(ctx: ActionContext, params: HotkeyParams) -> dict[str, Any]:
    ctx.input.hotkey(params.keys)
    return {"keys": params.keys}
