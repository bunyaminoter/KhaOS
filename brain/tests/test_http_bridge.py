"""Tests for BrainHttpBridge (/health and token-authenticated POST /ask)."""

from __future__ import annotations

import httpx

from khaos_brain.http_bridge import BrainHttpBridge
from khaos_brain.state import VoiceStateTracker


class _FakeAgent:
    def __init__(self) -> None:
        self.received: list[str] = []
        self.has_pending_confirmation = False
        self.pending_prompt: str | None = None

    async def handle(self, text: str) -> str:
        self.received.append(text)
        if "hata" in text:
            return "İşlem başarısız oldu: Test hatası"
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


async def test_http_bridge_status_tracks_state_and_errors() -> None:
    agent = _FakeAgent()
    state = VoiceStateTracker(model="qwen2.5:7b", stt_device="cuda")
    state.set_phase("wake", detail="Efendim?")
    state.set_audio_level(0.72)
    bridge = BrainHttpBridge(agent, "tok-status", host="127.0.0.1", port=0, state=state)
    assert await bridge.start() is True

    base = f"http://127.0.0.1:{bridge.bound_port}"
    try:
        async with httpx.AsyncClient() as client:
            unauth = await client.get(f"{base}/status")
            assert unauth.status_code == 401

            st = await client.get(f"{base}/status", headers={"X-KhaOS-Token": "tok-status"})
            assert st.status_code == 200
            data = st.json()
            assert data["phase"] == "wake"
            assert data["detail"] == "Efendim?"
            assert data["audio_level"] == 0.72
            assert data["stt_device"] == "cuda"

            await client.post(
                f"{base}/ask",
                headers={"X-KhaOS-Token": "tok-status"},
                json={"text": "hata oluştur"},
            )
            st2 = await client.get(f"{base}/status", headers={"X-KhaOS-Token": "tok-status"})
            body2 = st2.json()
            assert body2["phase"] == "idle"
            assert body2["last_user_text"] == "hata oluştur"
            assert len(body2["errors"]) == 1
            assert "Test hatası" in body2["errors"][0]["message"]
    finally:
        await bridge.stop()
