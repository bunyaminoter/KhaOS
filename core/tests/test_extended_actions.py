"""Unit tests for extended web, window, clipboard, screenshot, and app alias actions."""

from __future__ import annotations

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionRegistry


async def test_extended_app_aliases(registry: ActionRegistry, fake_ctx: ActionContext) -> None:
    res = await registry.dispatch(fake_ctx, "apps.list")
    assert res.ok
    names = {item["name"] for item in res.data["apps"]}
    assert {"youtube", "discord", "whatsapp", "steam", "epic", "edge", "opera", "vlc"}.issubset(names)

    for alias in ("youtube", "discord", "steam"):
        r_open = await registry.dispatch(fake_ctx, "apps.open", {"name": alias})
        assert r_open.ok and r_open.data["name"] == alias


async def test_web_open_url_and_search(registry: ActionRegistry, fake_ctx: ActionContext) -> None:
    bad = await registry.dispatch(fake_ctx, "web.open_url", {"url": "file:///C:/Windows/win.ini"})
    assert not bad.ok
    assert bad.error and bad.error.code == "invalid_params"

    bad_yt = await registry.dispatch(
        fake_ctx,
        "web.open_url",
        {"url": "https://www.youtube.com/watch?v=QZgkx8141g"},
    )
    assert not bad_yt.ok
    assert bad_yt.error and bad_yt.error.code == "invalid_params"

    ok_domain = await registry.dispatch(fake_ctx, "web.open_url", {"url": "youtube.com"})
    assert ok_domain.ok
    assert ok_domain.data["opened"] == "https://youtube.com"

    for engine, expected_host in (
        ("google", "google.com/search?q=khaos+pc"),
        ("youtube", "youtube.com/results?search_query=khaos+pc"),
        ("spotify", "open.spotify.com/search/khaos%20pc"),
        ("wikipedia", "tr.wikipedia.org/wiki/Special:Search?search=khaos+pc"),
    ):
        r = await registry.dispatch(
            fake_ctx,
            "web.search",
            {"query": "khaos pc", "engine": engine},
        )
        assert r.ok
        assert expected_host in r.data["opened"]


async def test_window_actions_and_confirmation(registry: ActionRegistry, fake_ctx: ActionContext) -> None:
    active = await registry.dispatch(fake_ctx, "window.active")
    assert active.ok and active.data["process"] == "Code.exe"

    listed = await registry.dispatch(fake_ctx, "window.list")
    assert listed.ok and len(listed.data["windows"]) == 2

    focused = await registry.dispatch(fake_ctx, "window.focus", {"query": "chrome"})
    assert focused.ok and focused.data["focused"] is True

    missing = await registry.dispatch(fake_ctx, "window.focus", {"query": "nonexistent"})
    assert not missing.ok and missing.error.code == "invalid_params"

    mini = await registry.dispatch(fake_ctx, "window.minimize_all")
    assert mini.ok and ("hotkey", (["win", "d"],)) in fake_ctx.input.calls

    close_no_confirm = await registry.dispatch(fake_ctx, "window.close_active")
    assert not close_no_confirm.ok
    assert close_no_confirm.error and close_no_confirm.error.code == "confirmation_required"

    close_ok = await registry.dispatch(fake_ctx, "window.close_active", {"confirm": True})
    assert close_ok.ok and ("hotkey", (["alt", "f4"],)) in fake_ctx.input.calls


async def test_clipboard_and_screenshot(registry: ActionRegistry, fake_ctx: ActionContext) -> None:
    set_res = await registry.dispatch(fake_ctx, "clipboard.set", {"text": "Merhaba KhaOS"})
    assert set_res.ok and set_res.data == {"copied": True, "length": 13}

    get_res = await registry.dispatch(fake_ctx, "clipboard.get")
    assert get_res.ok and get_res.data == {"text": "Merhaba KhaOS"}

    shot_res = await registry.dispatch(fake_ctx, "system.screenshot")
    assert shot_res.ok and ("hotkey", (["win", "print_screen"],)) in fake_ctx.input.calls


async def test_web_youtube_play_direct_and_fallback(
    registry: ActionRegistry,
    fake_ctx: ActionContext,
    monkeypatch,
) -> None:
    from khaos_core.actions import web as web_mod

    monkeypatch.setattr(web_mod, "_find_first_youtube_video", lambda q: "h5oHhGlWKf0")
    direct = await registry.dispatch(fake_ctx, "web.youtube_play", {"query": "seni dert etmeler"})
    assert direct.ok
    assert direct.data["video_id"] == "h5oHhGlWKf0"
    assert direct.data["method"] == "direct_video"
    assert direct.data["opened"] == "https://www.youtube.com/watch?v=h5oHhGlWKf0"

    monkeypatch.setattr(web_mod, "_find_first_youtube_video", lambda q: None)
    fallback = await registry.dispatch(fake_ctx, "web.youtube_play", {"query": "seni dert etmeler"})
    assert fallback.ok
    assert fallback.data["video_id"] is None
    assert fallback.data["method"] == "search_fallback"
    assert "youtube.com/results?search_query=" in fallback.data["opened"]
