"""Media playback actions."""

from __future__ import annotations

from typing import Any

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import EmptyParams, action


@action("media.play_pause", "Toggle media play or pause.", EmptyParams)
def media_play_pause(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    ctx.media.play_pause()
    return {"status": "toggled"}


@action("media.next", "Skip to the next media track.", EmptyParams)
def media_next(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    ctx.media.next_track()
    return {"status": "skipped_next"}


@action("media.previous", "Return to the previous media track.", EmptyParams)
def media_previous(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    ctx.media.previous_track()
    return {"status": "skipped_previous"}


@action("media.stop", "Pause or stop active media playback (Spotify, YouTube, etc.).", EmptyParams)
def media_stop(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    ctx.media.stop()
    return {"status": "stopped"}


@action("media.now_playing", "Get currently playing media metadata if available.", EmptyParams)
def media_now_playing(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    return ctx.media.now_playing()
