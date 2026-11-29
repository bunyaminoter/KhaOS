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
            assert ok.json() == {
                "ok": True,
                "reply": "cevap: ses seviyesi kaç?",
                "needs_confirmation": False,
            }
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


async def test_http_bridge_ask_audio_resamples_wav_and_runs_agent() -> None:
    import io
    import wave

    import numpy as np

    class _FakeSTT:
        def __init__(self) -> None:
            self.received_shapes: list[tuple[int, str]] = []
            self.prompts: list[str | None] = []

        async def transcribe(self, audio_int16: np.ndarray, *, initial_prompt: str | None = None) -> str:
            self.received_shapes.append((int(audio_int16.size), str(audio_int16.dtype)))
            self.prompts.append(initial_prompt)
            return "Spotify'ı aç"

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        samples = (np.sin(np.linspace(0, 20, 4000)) * 8000).astype(np.int16)
        wf.writeframes(samples.tobytes())

    agent = _FakeAgent()
    stt = _FakeSTT()
    state = VoiceStateTracker(model="qwen2.5:7b", stt_device="cuda")
    bridge = BrainHttpBridge(
        agent,
        "tok-audio",
        host="127.0.0.1",
        port=0,
        state=state,
        stt=stt,
        stt_prompt="Spotify",
    )
    assert await bridge.start() is True

    base = f"http://127.0.0.1:{bridge.bound_port}"
    try:
        async with httpx.AsyncClient() as client:
            res = await client.post(
                f"{base}/ask_audio?source=watch&speak=0",
                headers={"X-KhaOS-Token": "tok-audio", "Content-Type": "audio/wav"},
                content=buf.getvalue(),
            )
            assert res.status_code == 200
            body = res.json()
            assert body == {
                "ok": True,
                "transcript": "Spotify'ı aç",
                "reply": "cevap: Spotify'ı aç",
                "needs_confirmation": False,
            }
            # 4000 samples at 8kHz resampled to 8000 samples at 16kHz
            assert stt.received_shapes == [(8000, "int16")]
            assert stt.prompts == ["Spotify"]
            assert state.snapshot()["last_user_text"] == "Spotify'ı aç"
    finally:
        await bridge.stop()


def test_decode_audio_normalizes_quiet_clip() -> None:
    import io
    import wave

    import numpy as np

    from khaos_brain.http_bridge import decode_audio_to_16k_int16

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        # Quiet peak (~1000) + DC offset (+300)
        quiet = (np.sin(np.linspace(0, 20, 2000)) * 1000 + 300).astype(np.int16)
        wf.writeframes(quiet.tobytes())

    out = decode_audio_to_16k_int16(buf.getvalue())
    assert out.dtype == np.int16
    assert out.size == 4000
    # Gain capped at 8x -> peak ~8000 (much louder than 1000) and near zero mean
    assert int(np.max(np.abs(out))) >= 7000
    assert abs(float(np.mean(out))) < 50.0


async def test_http_bridge_ask_audio_uses_confirm_prompt_and_hotwords_when_pending() -> None:
    import io
    import wave

    import numpy as np

    from khaos_brain.audio.stt import CONFIRM_HOTWORDS, CONFIRM_PROMPT

    class _HotwordSTT:
        def __init__(self) -> None:
            self.calls: list[tuple[str | None, str | None, bool]] = []

        async def transcribe(
            self,
            audio_int16: np.ndarray,
            *,
            initial_prompt: str | None = None,
            vad_filter: bool = True,
            hotwords: str | None = None,
        ) -> str:
            self.calls.append((initial_prompt, hotwords, vad_filter))
            return "Onaylıyorum."

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        samples = (np.sin(np.linspace(0, 20, 4000)) * 8000).astype(np.int16)
        wf.writeframes(samples.tobytes())

    agent = _FakeAgent()
    agent.has_pending_confirmation = True
    stt = _HotwordSTT()
    bridge = BrainHttpBridge(
        agent,
        "tok-confirm",
        host="127.0.0.1",
        port=0,
        stt=stt,
        stt_prompt="Spotify",
    )
    assert await bridge.start() is True

    base = f"http://127.0.0.1:{bridge.bound_port}"
    try:
        async with httpx.AsyncClient() as client:
            res = await client.post(
                f"{base}/ask_audio?source=watch&speak=0",
                headers={"X-KhaOS-Token": "tok-confirm", "Content-Type": "audio/wav"},
                content=buf.getvalue(),
            )
            assert res.status_code == 200
            assert stt.calls == [(CONFIRM_PROMPT, CONFIRM_HOTWORDS, False)]
            assert agent.received == ["Onaylıyorum."]
    finally:
        await bridge.stop()
