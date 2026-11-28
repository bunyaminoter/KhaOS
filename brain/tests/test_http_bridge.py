"""Tests for BrainHttpBridge (/health and token-authenticated POST /ask)."""

from __future__ import annotations

import httpx

from khaos_brain.http_bridge import BrainHttpBridge


class _FakeAgent:
    def __init__(self) -> None:
        self.received: list[str] = []

    async def handle(self, text: str) -> str:
        self.received.append(text)
        return f"cevap: {text}"


async def test_http_bridge_health_auth_and_ask() -> None:
    agent = _FakeAgent()
    bridge = BrainHttpBridge(agent, "secret-tok", host="127.0.0.1", port=0)
    started = await bridge.start()
    assert started is True
    assert bridge.bound_port is not None

    base = f"http://127.0.0.1:{bridge.bound_port}"
    try:
        async with httpx.AsyncClient() as client:
            health = await client.get(f"{base}/health")
            assert health.status_code == 200
            assert health.json()["status"] == "ok"

            unauth = await client.post(f"{base}/ask", json={"text": "ses kaç?"})
            assert unauth.status_code == 401

            bad_tok = await client.post(
                f"{base}/ask",
                headers={"X-KhaOS-Token": "wrong"},
                json={"text": "ses kaç?"},
            )
            assert bad_tok.status_code == 401

            bad_body = await client.post(
                f"{base}/ask",
                headers={"X-KhaOS-Token": "secret-tok"},
                json={"text": "   "},
            )
            assert bad_body.status_code == 400

            ok = await client.post(
                f"{base}/ask",
                headers={"X-KhaOS-Token": "secret-tok"},
                json={"text": "ses seviyesi kaç?"},
            )
            assert ok.status_code == 200
            assert ok.json() == {"ok": True, "reply": "cevap: ses seviyesi kaç?"}
            assert agent.received == ["ses seviyesi kaç?"]
    finally:
        await bridge.stop()
