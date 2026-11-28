"""Windows clipboard read and write actions."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionParams, EmptyParams, action


class ClipboardSetParams(ActionParams):
    """Parameters for clipboard.set."""

    text: str = Field(max_length=4000, description="Text to copy to the clipboard.")


@action("clipboard.get", "Read current text from the Windows clipboard.", EmptyParams)
def clipboard_get(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    return {"text": ctx.system.get_clipboard()}


@action("clipboard.set", "Copy text to the Windows clipboard.", ClipboardSetParams)
def clipboard_set(ctx: ActionContext, params: ClipboardSetParams) -> dict[str, Any]:
    ctx.system.set_clipboard(params.text)
    return {"copied": True, "length": len(params.text)}
