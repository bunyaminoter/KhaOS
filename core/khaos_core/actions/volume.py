"""Master system volume actions."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionParams, EmptyParams, action


class VolumeSetParams(ActionParams):
    """Parameters for volume.set."""

    level: int = Field(ge=0, le=100, description="Target volume percentage (0-100).")


class VolumeStepParams(ActionParams):
    """Parameters for volume.up and volume.down."""

    step: int = Field(default=5, ge=1, le=100, description="Step percentage (1-100).")


class VolumeMuteParams(ActionParams):
    """Parameters for volume.mute."""

    state: bool | None = Field(
        default=None,
        description="True to mute, False to unmute, or null to toggle.",
    )


@action("volume.get", "Get current master system volume level and mute state.", EmptyParams)
def volume_get(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    return ctx.audio.get_volume()


@action("volume.set", "Set master system volume level (0-100).", VolumeSetParams)
def volume_set(ctx: ActionContext, params: VolumeSetParams) -> dict[str, Any]:
    return ctx.audio.set_volume(params.level)


@action("volume.up", "Increase master system volume by step percentage.", VolumeStepParams)
def volume_up(ctx: ActionContext, params: VolumeStepParams) -> dict[str, Any]:
    current = ctx.audio.get_volume()
    target = min(100, int(current["level"]) + params.step)
    return ctx.audio.set_volume(target)


@action("volume.down", "Decrease master system volume by step percentage.", VolumeStepParams)
def volume_down(ctx: ActionContext, params: VolumeStepParams) -> dict[str, Any]:
    current = ctx.audio.get_volume()
    target = max(0, int(current["level"]) - params.step)
    return ctx.audio.set_volume(target)


@action("volume.mute", "Mute, unmute, or toggle system audio.", VolumeMuteParams)
def volume_mute(ctx: ActionContext, params: VolumeMuteParams) -> dict[str, Any]:
    return ctx.audio.set_mute(params.state)
