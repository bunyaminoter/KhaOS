"""System telemetry, power, and display brightness actions."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import (
    ActionParams,
    ConfirmParams,
    EmptyParams,
    action,
)


class ShutdownParams(ActionParams):
    """Parameters for system.shutdown."""

    delay_s: int = Field(
        default=60,
        ge=0,
        le=86400,
        description="Shutdown delay in seconds.",
    )
    confirm: bool = Field(default=False, description="Must be true to schedule shutdown.")


class BrightnessSetParams(ActionParams):
    """Parameters for system.brightness_set."""

    level: int = Field(ge=0, le=100, description="Display brightness percentage (0-100).")


class CaptureScreenParams(ActionParams):
    """Parameters for system.capture_screen."""

    max_width: int = Field(default=1280, ge=320, le=1920, description="Maximum width in pixels for captured PNG.")


@action("system.stats", "Get CPU, RAM, and battery statistics.", EmptyParams)
def system_stats(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    return ctx.system.get_stats()


@action("system.lock", "Lock the Windows workstation.", EmptyParams)
def system_lock(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    ctx.system.lock()
    return {"locked": True}


@action("system.sleep", "Put the computer to sleep.", ConfirmParams, dangerous=True)
def system_sleep(ctx: ActionContext, params: ConfirmParams) -> dict[str, Any]:
    ctx.system.sleep()
    return {"sleeping": True}


@action(
    "system.shutdown",
    "Schedule a system shutdown after delay_s seconds.",
    ShutdownParams,
    dangerous=True,
)
def system_shutdown(ctx: ActionContext, params: ShutdownParams) -> dict[str, Any]:
    ctx.system.shutdown(params.delay_s)
    return {"scheduled": True, "delay_s": params.delay_s}


@action("system.cancel_shutdown", "Cancel a scheduled system shutdown.", EmptyParams)
def system_cancel_shutdown(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    ctx.system.cancel_shutdown()
    return {"cancelled": True}


@action("system.brightness_get", "Get current display brightness level.", EmptyParams)
def system_brightness_get(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    return ctx.system.get_brightness()


@action("system.brightness_set", "Set display brightness level (0-100).", BrightnessSetParams)
def system_brightness_set(ctx: ActionContext, params: BrightnessSetParams) -> dict[str, Any]:
    return ctx.system.set_brightness(params.level)


@action("system.screenshot", "Capture a Windows screenshot (Win+PrintScreen).", EmptyParams)
def system_screenshot(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    ctx.input.hotkey(["win", "print_screen"])
    return {"captured": True, "hint": "Saved to Pictures/Screenshots"}


@action(
    "system.capture_screen",
    "Capture the current primary screen as a resized PNG for visual analysis.",
    CaptureScreenParams,
)
def system_capture_screen(ctx: ActionContext, params: CaptureScreenParams) -> dict[str, Any]:
    return ctx.system.capture_screen(max_width=params.max_width)
