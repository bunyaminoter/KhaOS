"""Whitelisted application lifecycle actions."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionParams, EmptyParams, action
from khaos_core.config import AppAlias


class AppOpenParams(ActionParams):
    """Parameters for apps.open."""

    name: str = Field(min_length=1, description="Whitelisted application alias name.")


class AppCloseParams(ActionParams):
    """Parameters for apps.close."""

    name: str = Field(min_length=1, description="Whitelisted application alias name.")
    confirm: bool = Field(default=False, description="Must be true to terminate processes.")


def _resolve_alias(ctx: ActionContext, name: str) -> tuple[str, AppAlias]:
    key = name.strip().lower()
    alias = ctx.settings.app_aliases.get(key)
    if alias is None:
        raise ValueError(f"Unknown app alias: {name!r}")
    return key, alias


@action("apps.list", "List configured whitelisted application aliases.", EmptyParams)
def apps_list(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    items = [
        {"name": name, "launch": alias.launch, "process": alias.process}
        for name, alias in sorted(ctx.settings.app_aliases.items())
    ]
    return {"apps": items}


@action("apps.open", "Open a whitelisted application by alias.", AppOpenParams)
def apps_open(ctx: ActionContext, params: AppOpenParams) -> dict[str, Any]:
    key, alias = _resolve_alias(ctx, params.name)
    result = ctx.system.open_app(alias.launch)
    return {"name": key, **result}


@action(
    "apps.close",
    "Close processes matching a whitelisted application alias.",
    AppCloseParams,
    dangerous=True,
)
def apps_close(ctx: ActionContext, params: AppCloseParams) -> dict[str, Any]:
    key, alias = _resolve_alias(ctx, params.name)
    result = ctx.system.close_app(alias.process)
    return {"name": key, **result}
