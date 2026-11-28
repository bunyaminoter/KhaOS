"""Tests for ActionRegistry validation, confirmation guards, and dispatch."""

from __future__ import annotations

import pytest
from pydantic import Field

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import (
    Action,
    ActionParams,
    ActionRegistry,
    ConfirmParams,
    EmptyParams,
)


class SampleParams(ActionParams):
    count: int = Field(ge=1, le=10)


async def test_dispatch_unknown_action(registry: ActionRegistry, fake_ctx: ActionContext) -> None:
    res = await registry.dispatch(fake_ctx, "does.not_exist", {})
    assert not res.ok
    assert res.error is not None
    assert res.error.code == "unknown_action"


async def test_dispatch_invalid_params(registry: ActionRegistry, fake_ctx: ActionContext) -> None:
    res = await registry.dispatch(fake_ctx, "volume.set", {"level": 150})
    assert not res.ok
    assert res.error is not None
    assert res.error.code == "invalid_params"

    res_extra = await registry.dispatch(fake_ctx, "volume.get", {"unexpected": 1})
    assert not res_extra.ok
    assert res_extra.error is not None
    assert res_extra.error.code == "invalid_params"

    res_type = await registry.dispatch(fake_ctx, "volume.get", "bad")  # type: ignore[arg-type]
    assert not res_type.ok
    assert res_type.error is not None
    assert res_type.error.code == "invalid_params"


async def test_dispatch_dangerous_requires_confirm(
    registry: ActionRegistry, fake_ctx: ActionContext
) -> None:
    res_missing = await registry.dispatch(fake_ctx, "system.sleep", {})
    assert not res_missing.ok
    assert res_missing.error is not None
    assert res_missing.error.code == "confirmation_required"

    res_false = await registry.dispatch(fake_ctx, "system.sleep", {"confirm": False})
    assert not res_false.ok
    assert res_false.error is not None
    assert res_false.error.code == "confirmation_required"

    res_ok = await registry.dispatch(fake_ctx, "system.sleep", {"confirm": True})
    assert res_ok.ok
    assert res_ok.data == {"sleeping": True}


async def test_sync_and_async_handlers_and_errors(fake_ctx: ActionContext) -> None:
    reg = ActionRegistry()

    def sync_fn(ctx: ActionContext, params: SampleParams) -> dict[str, int]:
        return {"doubled": params.count * 2}

    async def async_fn(ctx: ActionContext, params: EmptyParams) -> dict[str, bool]:
        return {"async_ok": True}

    def failing_fn(ctx: ActionContext, params: ConfirmParams) -> dict[str, bool]:
        raise RuntimeError("boom")

    reg.register(Action("test.sync", "sync", SampleParams, False, sync_fn))
    reg.register(Action("test.async", "async", EmptyParams, False, async_fn))
    reg.register(Action("test.fail", "fail", ConfirmParams, True, failing_fn))

    r1 = await reg.dispatch(fake_ctx, "test.sync", {"count": 4})
    assert r1.ok and r1.data == {"doubled": 8}

    r2 = await reg.dispatch(fake_ctx, "test.async", {})
    assert r2.ok and r2.data == {"async_ok": True}

    r3 = await reg.dispatch(fake_ctx, "test.fail", {"confirm": True})
    assert not r3.ok
    assert r3.error is not None
    assert r3.error.code == "action_failed"


def test_list_schemas_contains_json_schema(registry: ActionRegistry) -> None:
    schemas = registry.list_schemas()
    names = {item["name"] for item in schemas}
    assert {"volume.set", "media.next", "mouse.move", "keyboard.hotkey", "apps.open", "system.stats"} <= names
    vol_set = next(item for item in schemas if item["name"] == "volume.set")
    assert "level" in vol_set["params_schema"]["properties"]


def test_duplicate_registration_raises() -> None:
    reg = ActionRegistry()
    act = Action("dup.act", "d", EmptyParams, False, lambda c, p: {})
    reg.register(act)
    with pytest.raises(ValueError):
        reg.register(act)
