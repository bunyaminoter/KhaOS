"""Real WebSocket integration tests between CoreClient and KhaOS Core FastAPI app."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
import uvicorn

from khaos_brain.core_client import CoreAuthError, CoreClient
from khaos_core.actions.context import create_fake_context
from khaos_core.config import Settings
from khaos_core.server.app import create_app


@asynccontextmanager
async def _running_core(tmp_path) -> AsyncIterator[tuple[str, str]]:
    token = "test-token-brain"
    settings = Settings(host="127.0.0.1", ws_port=0, udp_port=0, token=token)
    ctx = create_fake_context(settings)
    app = create_app(settings=settings, ctx=ctx, start_udp=False)

    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())

    try:
        while not server.started:
            await asyncio.sleep(0.02)
            if task.done():
                task.result()
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"ws://127.0.0.1:{port}/ws", token
    finally:
        server.should_exit = True
        await task
        ctx.close()


async def test_core_client_connect_list_and_call(tmp_config_dir) -> None:
    async with _running_core(tmp_config_dir) as (ws_url, token):
        async with CoreClient(ws_url, token) as client:
            assert client.session is not None
            actions = await client.list_actions()
            assert len(actions) == 43
            names = {a["name"] for a in actions}
            assert "system.capture_screen" in names
            assert "volume.set" in names
            assert "web.search" in names
            assert "web.youtube_play" in names
            assert "window.focus" in names
            assert "clipboard.get" in names
            assert "whatsapp.send_message" in names
            assert "whatsapp.contacts_sync" in names

            res = await client.call("volume.set", {"level": 40})
            assert res["ok"] is True
            assert res["data"]["level"] == 40


async def test_core_client_rejects_bad_token(tmp_config_dir) -> None:
    async with _running_core(tmp_config_dir) as (ws_url, _token):
        client = CoreClient(ws_url, "wrong-token")
        with pytest.raises(CoreAuthError):
            await client.connect()
        await client.close()


async def test_core_client_handles_large_payload_and_auto_reconnects(
    tmp_config_dir, monkeypatch
) -> None:
    from khaos_core.backends.fake import FakeSystemBackend

    monkeypatch.setattr(
        FakeSystemBackend,
        "capture_screen",
        lambda self, max_width=1280: {
            "mime_type": "image/png",
            "width": 1280,
            "height": 720,
            "image_b64": "A" * 1_250_000,
        },
    )
    async with _running_core(tmp_config_dir) as (ws_url, token):
        async with CoreClient(ws_url, token) as client:
            # Test >1 MiB payload tolerance (previous 1009 failure threshold was 1 MiB)
            cap_res = await client.call("system.capture_screen", {"max_width": 1280})
            assert cap_res["ok"] is True
            assert len(cap_res["data"]["image_b64"]) == 1_250_000

            # Force close underlying WebSocket and confirm next call reconnects transparently
            assert client._ws is not None
            await client._ws.close()
            await asyncio.sleep(0.05)
            vol_res = await client.call("volume.get", {})
            assert vol_res["ok"] is True
