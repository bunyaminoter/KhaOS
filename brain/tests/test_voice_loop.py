"""End-to-end unit tests for run_voice (wait-for-command + beep, single-breath, non-wake)."""

from __future__ import annotations

import asyncio
import time

import numpy as np
import pytest

from khaos_brain.audio.stt import CONFIRM_HOTWORDS, CONFIRM_PROMPT, WAKE_PROMPT
from khaos_brain.config import BrainSettings
from khaos_brain.voice_loop import run_voice


def _silence(frames: int, frame_samples: int = 1280) -> list[np.ndarray]:
    return [np.zeros(frame_samples, dtype=np.int16) for _ in range(frames)]


def _sine_frames(frames: int, amp: int = 4000, frame_samples: int = 1280) -> list[np.ndarray]:
    t = np.arange(frame_samples, dtype=np.float32) / 16000.0
    wave = (amp * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.int16)
    return [wave.copy() for _ in range(frames)]


class _FakeMic:
    def __init__(self, frames: list[np.ndarray]) -> None:
        self._frames = list(frames)

    async def __aenter__(self) -> _FakeMic:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    def drain(self) -> None:
        return None

    async def read(self) -> np.ndarray:
        if not self._frames:
            raise asyncio.CancelledError()
        return self._frames.pop(0)


class _FakeSTT:
    def __init__(self, transcripts: list[str]) -> None:
        self._transcripts = list(transcripts)
        self.prompts: list[str | None] = []

    async def transcribe(
        self,
        audio_int16: np.ndarray,
        *,
        initial_prompt: str | None = None,
    ) -> str:
        self.prompts.append(initial_prompt)
        return self._transcripts.pop(0) if self._transcripts else ""


class _FakeAgent:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.has_pending_confirmation = False

    async def handle(self, text: str) -> str:
        self.calls.append(text)
        return f"yanıt: {text}"


class _FakeTTS:
    def __init__(self) -> None:
        self.spoken: list[str] = []

    async def say(self, text: str) -> None:
        self.spoken.append(text)


async def test_voice_loop_wait_for_command_plays_beep_and_runs_command() -> None:
    frames = _silence(3) + _sine_frames(6) + _silence(8) + _sine_frames(6) + _silence(12)
    stt = _FakeSTT(["Hey KhaOS.", "ses seviyesi kaç?"])
    agent = _FakeAgent()
    tts = _FakeTTS()
    beeps: list[int] = []
    settings = BrainSettings(wake_mode="whisper", wake_silence_ms=500, silence_ms=800)

    with pytest.raises(asyncio.CancelledError):
        await run_voice(
            agent,  # type: ignore[arg-type]
            settings,
            use_wake=True,
            use_ptt=False,
            tts=tts,
            beep_fn=lambda: beeps.append(1),
            mic_factory=lambda: _FakeMic(frames),
            stt_override=stt,
        )

    assert len(beeps) == 1
    assert stt.prompts == [
        WAKE_PROMPT,
        settings.stt_command_prompt,
    ]
    assert agent.calls == ["ses seviyesi kaç?"]
    assert tts.spoken == ["yanıt: ses seviyesi kaç?"]


async def test_voice_loop_single_breath_command_skips_beep() -> None:
    frames = _silence(3) + _sine_frames(6) + _silence(8)
    stt = _FakeSTT(["Hey KhaOS, sesi 40 yap"])
    agent = _FakeAgent()
    tts = _FakeTTS()
    beeps: list[int] = []
    settings = BrainSettings(wake_mode="whisper", wake_silence_ms=500, silence_ms=800)

    with pytest.raises(asyncio.CancelledError):
        await run_voice(
            agent,  # type: ignore[arg-type]
            settings,
            use_wake=True,
            use_ptt=False,
            tts=tts,
            beep_fn=lambda: beeps.append(1),
            mic_factory=lambda: _FakeMic(frames),
            stt_override=stt,
        )

    assert len(beeps) == 0
    assert agent.calls == ["sesi 40 yap"]
    assert tts.spoken == ["yanıt: sesi 40 yap"]


async def test_voice_loop_ignores_non_wake_speech() -> None:
    frames = _silence(3) + _sine_frames(6) + _silence(8)
    stt = _FakeSTT(["bugün hava çok güzel"])
    agent = _FakeAgent()
    tts = _FakeTTS()
    beeps: list[int] = []
    settings = BrainSettings(wake_mode="whisper", wake_silence_ms=500, silence_ms=800)

    with pytest.raises(asyncio.CancelledError):
        await run_voice(
            agent,  # type: ignore[arg-type]
            settings,
            use_wake=True,
            use_ptt=False,
            tts=tts,
            beep_fn=lambda: beeps.append(1),
            mic_factory=lambda: _FakeMic(frames),
            stt_override=stt,
        )

    assert len(beeps) == 0
    assert agent.calls == []
    assert tts.spoken == []


async def test_voice_loop_uses_tts_ack_when_no_beep_fn() -> None:
    frames = _silence(3) + _sine_frames(6) + _silence(8) + _sine_frames(6) + _silence(12)
    stt = _FakeSTT(["Hey KhaOS.", "ses seviyesi kaç?"])
    agent = _FakeAgent()
    tts = _FakeTTS()
    settings = BrainSettings(
        wake_mode="whisper",
        wake_silence_ms=500,
        silence_ms=800,
        wake_ack_phrase="Efendim?",
    )

    with pytest.raises(asyncio.CancelledError):
        await run_voice(
            agent,  # type: ignore[arg-type]
            settings,
            use_wake=True,
            use_ptt=False,
            tts=tts,
            mic_factory=lambda: _FakeMic(frames),
            stt_override=stt,
        )

    assert tts.spoken == ["Efendim?", "yanıt: ses seviyesi kaç?"]
    assert agent.calls == ["ses seviyesi kaç?"]


async def test_voice_loop_uses_turkish_confirm_prompt_and_hotwords_when_pending() -> None:
    class _HotwordSTT:
        def __init__(self) -> None:
            self.calls: list[tuple[str | None, str | None]] = []

        async def transcribe(
            self,
            audio_int16: np.ndarray,
            *,
            initial_prompt: str | None = None,
            hotwords: str | None = None,
        ) -> str:
            self.calls.append((initial_prompt, hotwords))
            return "Onaylıyorum."

    frames = _silence(3) + _sine_frames(6) + _silence(8)
    stt = _HotwordSTT()
    agent = _FakeAgent()
    agent.has_pending_confirmation = True
    agent.pending_created_at = time.monotonic()  # type: ignore[attr-defined]
    tts = _FakeTTS()
    settings = BrainSettings(wake_mode="whisper", wake_silence_ms=500, silence_ms=800)

    with pytest.raises(asyncio.CancelledError):
        await run_voice(
            agent,  # type: ignore[arg-type]
            settings,
            use_wake=True,
            use_ptt=False,
            tts=tts,
            mic_factory=lambda: _FakeMic(frames),
            stt_override=stt,
        )

    assert stt.calls == [(CONFIRM_PROMPT, CONFIRM_HOTWORDS)]
    assert agent.calls == ["Onaylıyorum."]


async def test_voice_loop_actively_listens_for_confirmation_after_prompt() -> None:
    class _ActiveConfirmAgent:
        def __init__(self) -> None:
            self.calls: list[str] = []
            self.has_pending_confirmation = False
            self.pending_prompt: str | None = None

        async def handle(self, text: str) -> str:
            self.calls.append(text)
            if text == "Abime merhaba yaz":
                self.has_pending_confirmation = True
                self.pending_prompt = "abim kişisine 'merhaba' WhatsApp mesajı gönderme işlemi yapılacak. Onaylıyor musun?"
                return self.pending_prompt
            if self.has_pending_confirmation and "onay" in text.lower():
                self.has_pending_confirmation = False
                self.pending_prompt = None
                return "Mesaj gönderildi."
            return "Tamam."

    class _ConfirmSTT:
        def __init__(self) -> None:
            self.calls: list[tuple[str | None, str | None]] = []
            self._replies = ["Hey KhaOS.", "Abime merhaba yaz", "Onaylıyorum."]

        async def transcribe(
            self,
            audio_int16: np.ndarray,
            *,
            initial_prompt: str | None = None,
            hotwords: str | None = None,
        ) -> str:
            self.calls.append((initial_prompt, hotwords))
            return self._replies.pop(0) if self._replies else ""

    frames = (
        _silence(3)
        + _sine_frames(6)
        + _silence(8)
        + _sine_frames(6)
        + _silence(10)
        + _sine_frames(6)
        + _silence(10)
    )
    stt = _ConfirmSTT()
    agent = _ActiveConfirmAgent()
    tts = _FakeTTS()
    settings = BrainSettings(wake_mode="whisper", wake_silence_ms=500, silence_ms=650)

    with pytest.raises(asyncio.CancelledError):
        await run_voice(
            agent,  # type: ignore[arg-type]
            settings,
            use_wake=True,
            use_ptt=False,
            tts=tts,
            beep_fn=lambda: None,
            mic_factory=lambda: _FakeMic(frames),
            stt_override=stt,
        )

    assert stt.calls == [
        (WAKE_PROMPT, None),
        (settings.stt_command_prompt, None),
        (CONFIRM_PROMPT, CONFIRM_HOTWORDS),
    ]
    assert agent.calls == ["Abime merhaba yaz", "Onaylıyorum."]
    assert tts.spoken[-1] == "Mesaj gönderildi."


async def test_voice_loop_ignores_low_ambient_noise_without_calling_stt() -> None:
    frames = _silence(3) + _sine_frames(8, amp=350) + _silence(8)
    stt = _FakeSTT(["Hey KhaOS."])
    agent = _FakeAgent()
    tts = _FakeTTS()
    settings = BrainSettings(wake_mode="whisper", wake_silence_ms=500, silence_ms=800)

    with pytest.raises(asyncio.CancelledError):
        await run_voice(
            agent,  # type: ignore[arg-type]
            settings,
            use_wake=True,
            use_ptt=False,
            tts=tts,
            mic_factory=lambda: _FakeMic(frames),
            stt_override=stt,
        )

    assert stt.prompts == []
    assert agent.calls == []


async def test_voice_loop_auto_recovers_mic_on_headphone_hotplug_or_stall() -> None:
    class _HotplugMic:
        def __init__(self) -> None:
            self._pre_frames: list[np.ndarray | None] = [None, None]
            self._post_frames = _silence(2) + _sine_frames(6) + _silence(8)
            self.reopened = 0
            self._stalled = True

        async def __aenter__(self) -> _HotplugMic:
            return self

        async def __aexit__(self, exc_type, exc, tb) -> None:
            return None

        def drain(self) -> None:
            return None

        def needs_reopen(self) -> str | None:
            return "device_changed" if self._stalled else None

        async def areopen(self) -> bool:
            self.reopened += 1
            self._stalled = False
            return True

        async def read(self) -> np.ndarray:
            if self._stalled:
                await asyncio.sleep(0.25)
                return np.zeros(1280, dtype=np.int16)
            if not self._post_frames:
                raise asyncio.CancelledError()
            return self._post_frames.pop(0)

    mic = _HotplugMic()
    stt = _FakeSTT(["Hey KhaOS, sesi 50 yap"])
    agent = _FakeAgent()
    tts = _FakeTTS()
    settings = BrainSettings(wake_mode="whisper", wake_silence_ms=500, silence_ms=800)

    with pytest.raises(asyncio.CancelledError):
        await run_voice(
            agent,  # type: ignore[arg-type]
            settings,
            use_wake=True,
            use_ptt=False,
            tts=tts,
            mic_factory=lambda: mic,
            stt_override=stt,
        )

    assert mic.reopened == 1
    assert agent.calls == ["sesi 50 yap"]


def test_mic_stream_needs_reopen_detects_topology_and_stall() -> None:
    from khaos_brain.audio.mic import MicStream

    sigs = [
        ("cap-laptop", "cap-laptop", "ren-spk", "ren-spk", 2),
        ("cap-headset", "cap-headset", "ren-headset", "ren-headset", 4),
    ]
    mic = MicStream(topology_fn=lambda: sigs[0])

    class _DummySDStream:
        active = True
        device = 0

        def stop(self) -> None:
            pass

        def close(self) -> None:
            pass

    t0 = 100.0
    mic._stream = _DummySDStream()
    mic._last_frame_at = t0
    mic._topology_sig = sigs[0]
    mic._last_topology_check_at = t0

    assert mic.needs_reopen(now=t0 + 0.5) is None
    # Frame stall >= 1.2s
    assert mic.needs_reopen(now=t0 + 1.5) == "frame_stall"

    # Fresh frame, but audio topology changed (headphone plugged in)
    mic._last_frame_at = t0 + 1.8
    mic._topology_fn = lambda: sigs[1]
    assert mic.needs_reopen(now=t0 + 2.0) == "device_changed"


async def test_voice_loop_session_lifecycle_hey_khaos_then_khaos_then_close() -> None:
    def _utt() -> list[np.ndarray]:
        return _silence(3) + _sine_frames(6) + _silence(10)

    # 7 utterances covering the complete user scenario:
    # 1. "KhaOS YouTube'u aç" BEFORE "Hey KhaOS" -> ignored!
    # 2. "Hey KhaOS" -> says "Efendim?", starts session, keeps listening ->
    # 3. "YouTube'u aç" -> runs!
    # 4. "KhaOS Chrome'u aç" -> runs without "Hey"!
    # 5. "Khoas" -> says "Efendim?", keeps listening ->
    # 6. "sesi 30 yap" -> runs!
    # 7. "KhaOS kendini kapat" -> closes session ("Tamam, beklemedeyim.")!
    # 8. "KhaOS Spotify aç" AFTER session closed -> ignored again!
    frames = _utt() * 8
    stt = _FakeSTT(
        [
            "KhaOS YouTube'u aç",
            "Hey KhaOS",
            "YouTube'u aç",
            "KhaOS Chrome'u aç",
            "Khoas",
            "sesi 30 yap",
            "KhaOS kendini kapat",
            "KhaOS Spotify aç",
        ]
    )
    agent = _FakeAgent()
    tts = _FakeTTS()
    settings = BrainSettings(
        wake_mode="whisper",
        wake_silence_ms=500,
        silence_ms=650,
        wake_ack_phrase="Efendim?",
    )

    with pytest.raises(asyncio.CancelledError):
        await run_voice(
            agent,  # type: ignore[arg-type]
            settings,
            use_wake=True,
            use_ptt=False,
            tts=tts,
            mic_factory=lambda: _FakeMic(frames),
            stt_override=stt,
        )

    assert agent.calls == [
        "YouTube'u aç",
        "Chrome'u aç",
        "sesi 30 yap",
    ]
    assert tts.spoken == [
        "Efendim?",
        "yanıt: YouTube'u aç",
        "yanıt: Chrome'u aç",
        "Efendim?",
        "yanıt: sesi 30 yap",
        "Tamam, beklemedeyim.",
    ]
