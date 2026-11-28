"""Window inspection and switching actions."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionParams, ConfirmParams, EmptyParams, action


class FocusWindowParams(ActionParams):
    """Parameters for window.focus."""

    query: str = Field(
        min_length=1,
        max_length=200,
        description="Window title or process name substring to focus.",
    )


@action("window.active", "Get the currently focused foreground window.", EmptyParams)
def window_active(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    return ctx.system.get_active_window()


@action("window.list", "List visible open desktop windows.", EmptyParams)
def window_list(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    return {"windows": ctx.system.list_windows()}


@action("window.focus", "Bring a matching open window to the foreground.", FocusWindowParams)
def window_focus(ctx: ActionContext, params: FocusWindowParams) -> dict[str, Any]:
    return ctx.system.focus_window(params.query)


@action("window.minimize_all", "Minimize all windows and show desktop (Win+D).", EmptyParams)
def window_minimize_all(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    ctx.input.hotkey(["win", "d"])
    return {"minimized_all": True}


@action(
    "window.close_active",
    "Close the currently active window (Alt+F4).",
    ConfirmParams,
    dangerous=True,
)
def window_close_active(ctx: ActionContext, params: ConfirmParams) -> dict[str, Any]:
    ctx.input.hotkey(["alt", "f4"])
    return {"closed_active": True}
