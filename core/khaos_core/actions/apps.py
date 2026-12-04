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


_SPOKEN_SYNONYMS: dict[str, str] = {
    "google chrome": "chrome",
    "googlechrome": "chrome",
    "google": "chrome",
    "opera gx": "opera",
    "operagx": "opera",
    "microsoft edge": "edge",
    "microsoftedge": "edge",
    "vs code": "vscode",
    "visual studio code": "vscode",
    "visualstudiocode": "vscode",
    "code": "vscode",
    "epic games": "epic",
    "epicgames": "epic",
    "epic games launcher": "epic",
    "epicgameslauncher": "epic",
    "riot games": "riot",
    "riotgames": "riot",
    "riot client": "riot",
    "riotclient": "riot",
    "windows terminal": "terminal",
    "windowsterminal": "terminal",
    "komut istemi": "terminal",
    "komutistemi": "terminal",
    "cmd": "terminal",
    "powershell": "terminal",
    "not defteri": "notepad",
    "notdefteri": "notepad",
    "hesap makinesi": "calculator",
    "hesapmakinesi": "calculator",
    "calc": "calculator",
    "dosya gezgini": "explorer",
    "dosyagezgini": "explorer",
    "bu bilgisayar": "explorer",
    "bubilgisayar": "explorer",
}


def _resolve_alias(ctx: ActionContext, name: str) -> tuple[str, AppAlias]:
    raw_key = " ".join(name.replace("İ", "i").replace("I", "ı").lower().split())
    if raw_key.endswith(".exe"):
        raw_key = raw_key[:-4].strip()
    compact_key = raw_key.replace(" ", "").replace("-", "").replace("_", "")

    for candidate in (
        raw_key,
        compact_key,
        _SPOKEN_SYNONYMS.get(raw_key, ""),
        _SPOKEN_SYNONYMS.get(compact_key, ""),
    ):
        if candidate and candidate in ctx.settings.app_aliases:
            return candidate, ctx.settings.app_aliases[candidate]

    for alias_key, alias in ctx.settings.app_aliases.items():
        proc_stem = alias.process.lower().removesuffix(".exe")
        if raw_key in {proc_stem} or compact_key == proc_stem.replace(" ", ""):
            return alias_key, alias

    raise ValueError(f"Unknown app alias: {name!r}")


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
)
def apps_close(ctx: ActionContext, params: AppCloseParams) -> dict[str, Any]:
    key, alias = _resolve_alias(ctx, params.name)
    result = ctx.system.close_app(alias.process)
    return {"name": key, **result}
