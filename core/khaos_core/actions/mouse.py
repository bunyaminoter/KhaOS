"""Mouse control actions."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionParams, action


class MouseMoveParams(ActionParams):
    """Parameters for mouse.move."""

    dx: int = Field(description="Relative horizontal movement in pixels.")
    dy: int = Field(description="Relative vertical movement in pixels.")


class MouseMoveToParams(ActionParams):
    """Parameters for mouse.move_to."""

    x: int = Field(ge=0, description="Absolute X coordinate.")
    y: int = Field(ge=0, description="Absolute Y coordinate.")


class MouseClickParams(ActionParams):
    """Parameters for mouse.click."""

    button: Literal["left", "right", "middle"] = Field(
        default="left",
        description="Mouse button to click.",
    )
    double: bool = Field(default=False, description="Whether to double-click.")


class MouseScrollParams(ActionParams):
    """Parameters for mouse.scroll."""

    dy: int = Field(description="Vertical scroll steps (positive=up, negative=down).")
    dx: int = Field(default=0, description="Horizontal scroll steps.")


@action("mouse.move", "Move mouse cursor by a relative offset.", MouseMoveParams)
def mouse_move(ctx: ActionContext, params: MouseMoveParams) -> dict[str, Any]:
    x, y = ctx.input.move(params.dx, params.dy)
    return {"x": x, "y": y}


@action("mouse.move_to", "Move mouse cursor to absolute screen coordinates.", MouseMoveToParams)
def mouse_move_to(ctx: ActionContext, params: MouseMoveToParams) -> dict[str, Any]:
    x, y = ctx.input.move_to(params.x, params.y)
    return {"x": x, "y": y}


@action("mouse.click", "Click or double-click a mouse button.", MouseClickParams)
def mouse_click(ctx: ActionContext, params: MouseClickParams) -> dict[str, Any]:
    ctx.input.click(params.button, params.double)
    return {"button": params.button, "double": params.double}


@action("mouse.scroll", "Scroll mouse wheel vertically and/or horizontally.", MouseScrollParams)
def mouse_scroll(ctx: ActionContext, params: MouseScrollParams) -> dict[str, Any]:
    ctx.input.scroll(params.dx, params.dy)
    return {"dx": params.dx, "dy": params.dy}
