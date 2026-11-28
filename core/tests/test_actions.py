"""Tests for all 6 action modules using fake backends."""

from __future__ import annotations

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionRegistry


async def test_media_actions(registry: ActionRegistry, fake_ctx: ActionContext) -> None:
    assert (await registry.dispatch(fake_ctx, "media.play_pause")).ok
    assert (await registry.dispatch(fake_ctx, "media.next")).ok
    assert (await registry.dispatch(fake_ctx, "media.previous")).ok
    assert (await registry.dispatch(fake_ctx, "media.stop")).ok
    np = await registry.dispatch(fake_ctx, "media.now_playing")
    assert np.ok and np.data is not None
    assert np.data["title"] == "Test Track"
    assert fake_ctx.media.calls == [
        "play_pause",
        "next_track",
        "previous_track",
        "stop",
        "now_playing",
    ]


async def test_volume_actions(registry: ActionRegistry, fake_ctx: ActionContext) -> None:
    r0 = await registry.dispatch(fake_ctx, "volume.get")
    assert r0.ok and r0.data == {"level": 50, "muted": False}

    r1 = await registry.dispatch(fake_ctx, "volume.set", {"level": 95})
    assert r1.ok and r1.data == {"level": 95, "muted": False}

    r2 = await registry.dispatch(fake_ctx, "volume.up", {"step": 10})
    assert r2.ok and r2.data == {"level": 100, "muted": False}

    r3 = await registry.dispatch(fake_ctx, "volume.down", {"step": 25})
    assert r3.ok and r3.data == {"level": 75, "muted": False}

    r4 = await registry.dispatch(fake_ctx, "volume.mute", {})
    assert r4.ok and r4.data == {"level": 75, "muted": True}

    r5 = await registry.dispatch(fake_ctx, "volume.mute", {"state": False})
    assert r5.ok and r5.data == {"level": 75, "muted": False}


async def test_mouse_actions(registry: ActionRegistry, fake_ctx: ActionContext) -> None:
    r1 = await registry.dispatch(fake_ctx, "mouse.move", {"dx": 15, "dy": -20})
    assert r1.ok and r1.data == {"x": 115, "y": 80}

    r2 = await registry.dispatch(fake_ctx, "mouse.move_to", {"x": 500, "y": 300})
    assert r2.ok and r2.data == {"x": 500, "y": 300}

    r3 = await registry.dispatch(fake_ctx, "mouse.click", {"button": "right", "double": True})
    assert r3.ok

    r4 = await registry.dispatch(fake_ctx, "mouse.scroll", {"dy": -3, "dx": 1})
    assert r4.ok

    assert ("click", ("right", True)) in fake_ctx.input.calls
    assert ("scroll", (1, -3)) in fake_ctx.input.calls


async def test_keyboard_actions(registry: ActionRegistry, fake_ctx: ActionContext) -> None:
    r1 = await registry.dispatch(fake_ctx, "keyboard.type_text", {"text": "Merhaba KhaOS"})
    assert r1.ok and r1.data == {"length": 13}

    r2 = await registry.dispatch(fake_ctx, "keyboard.press", {"key": "enter"})
    assert r2.ok

    r3 = await registry.dispatch(fake_ctx, "keyboard.hotkey", {"keys": ["ctrl", "shift", "esc"]})
    assert r3.ok

    r_bad = await registry.dispatch(fake_ctx, "keyboard.press", {"key": "nonexistent_key_xyz"})
    assert not r_bad.ok and r_bad.error is not None
    assert r_bad.error.code == "invalid_params"

    r_bad_hk = await registry.dispatch(fake_ctx, "keyboard.hotkey", {"keys": ["ctrl", "bogus_key"]})
    assert not r_bad_hk.ok and r_bad_hk.error is not None
    assert r_bad_hk.error.code == "invalid_params"


async def test_apps_actions(registry: ActionRegistry, fake_ctx: ActionContext) -> None:
    listed = await registry.dispatch(fake_ctx, "apps.list")
    assert listed.ok and listed.data is not None
    names = {item["name"] for item in listed.data["apps"]}
    assert "notepad" in names and "spotify" in names

    opened = await registry.dispatch(fake_ctx, "apps.open", {"name": "spotify"})
    assert opened.ok and opened.data is not None
    assert opened.data["launched"] == "spotify:"

    unknown = await registry.dispatch(fake_ctx, "apps.open", {"name": "rm -rf /"})
    assert not unknown.ok and unknown.error is not None
    assert unknown.error.code == "invalid_params"

    close_no_confirm = await registry.dispatch(fake_ctx, "apps.close", {"name": "notepad"})
    assert not close_no_confirm.ok and close_no_confirm.error is not None
    assert close_no_confirm.error.code == "confirmation_required"

    close_ok = await registry.dispatch(
        fake_ctx, "apps.close", {"name": "notepad", "confirm": True}
    )
    assert close_ok.ok and close_ok.data is not None
    assert close_ok.data["closed_count"] == 1


async def test_system_actions(registry: ActionRegistry, fake_ctx: ActionContext) -> None:
    stats = await registry.dispatch(fake_ctx, "system.stats")
    assert stats.ok and stats.data is not None
    assert "cpu_percent" in stats.data

    lock = await registry.dispatch(fake_ctx, "system.lock")
    assert lock.ok and lock.data == {"locked": True}

    sd_req = await registry.dispatch(fake_ctx, "system.shutdown", {"delay_s": 30})
    assert not sd_req.ok and sd_req.error is not None
    assert sd_req.error.code == "confirmation_required"

    sd_ok = await registry.dispatch(
        fake_ctx, "system.shutdown", {"delay_s": 30, "confirm": True}
    )
    assert sd_ok.ok and sd_ok.data == {"scheduled": True, "delay_s": 30}

    cancel = await registry.dispatch(fake_ctx, "system.cancel_shutdown")
    assert cancel.ok and cancel.data == {"cancelled": True}

    b_get = await registry.dispatch(fake_ctx, "system.brightness_get")
    assert b_get.ok and b_get.data == {"level": 70, "displays": [70]}

    b_set = await registry.dispatch(fake_ctx, "system.brightness_set", {"level": 40})
    assert b_set.ok and b_set.data == {"level": 40, "displays": [40]}
