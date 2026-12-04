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

    close_ok = await registry.dispatch(fake_ctx, "window.close_active")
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


def test_youtube_parser_rejects_shorts_and_unrelated_results() -> None:
    from khaos_core.actions.web import _youtube_video_from_html

    html = '''<script>var ytInitialData = {"contents": [
      {"reelItemRenderer": {"videoId": "SH0RTS00001"}},
      {"videoRenderer": {"videoId": "unrelated01", "title": {"runs": [{"text": "Rastgele kedi videosu"}]}}},
      {"videoRenderer": {"videoId": "matching001", "title": {"runs": [{"text": "Seni Dert Etmeler - canlı performans"}]},
        "navigationEndpoint": {"commandMetadata": {"webCommandMetadata": {"url": "/watch?v=matching001"}}}}},
      {"videoRenderer": {"videoId": "babymons001", "title": {"runs": [{"text": "BABYMONSTER - 'PSYCHO' M/V"}]},
        "navigationEndpoint": {"commandMetadata": {"webCommandMetadata": {"url": "/watch?v=babymons001"}}}}}
    ]};</script>'''
    assert _youtube_video_from_html(html, "seni dert etmeler") == "matching001"
    assert _youtube_video_from_html(html, "Baby Monster Psycho") == "babymons001"
    assert _youtube_video_from_html(html, "başka şarkı") is None


async def test_youtube_play_rejects_generic_query(registry: ActionRegistry, fake_ctx: ActionContext) -> None:
    result = await registry.dispatch(fake_ctx, "web.youtube_play", {"query": "YouTube video"})
    assert not result.ok and result.error.code == "invalid_params"
    assert not any(name == "open_url" for name, _ in fake_ctx.system.calls)


async def test_apps_spoken_synonyms_and_utf8_bom_config(
    registry: ActionRegistry,
    fake_ctx: ActionContext,
    tmp_path,
) -> None:
    from khaos_core.config import load_settings

    close_res = await registry.dispatch(fake_ctx, "apps.close", {"name": "Google Chrome"})
    assert close_res.ok and close_res.data["name"] == "chrome"

    open_res = await registry.dispatch(fake_ctx, "apps.open", {"name": "Hesap Makinesi"})
    assert open_res.ok and open_res.data["name"] == "calculator"

    bom_cfg = tmp_path / "config.json"
    bom_cfg.write_bytes(b"\xef\xbb\xbf" + b'{"host": "127.0.0.1", "ws_port": 8765, "token": "bom-ok"}')
    loaded = load_settings(bom_cfg)
    assert loaded.token == "bom-ok"

    # Spoken search wrapper ("Google'da ... araştır/araçtır") is stripped in web.search
    s_res = await registry.dispatch(
        fake_ctx,
        "web.search",
        {"query": "Google'da diyot lazer araçtır.", "engine": "google"},
    )
    assert s_res.ok and s_res.data["query"] == "diyot lazer"
    assert "q=diyot+lazer" in s_res.data["opened"]


async def test_system_capture_screen_returns_valid_png(
    registry: ActionRegistry,
    fake_ctx: ActionContext,
) -> None:
    import base64

    from khaos_core.backends.screen_win import encode_rgb_to_png

    # Validate pure-stdlib PNG encoder
    png = encode_rgb_to_png(b"\xff\x00\x00\x00\xff\x00", 2, 1)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")

    cap_res = await registry.dispatch(fake_ctx, "system.capture_screen", {"max_width": 800})
    assert cap_res.ok
    assert cap_res.data["mime_type"] == "image/png"
    decoded = base64.b64decode(cap_res.data["image_b64"])
    assert decoded.startswith(b"\x89PNG\r\n\x1a\n")
    assert ("capture_screen", (800,)) in fake_ctx.system.calls
