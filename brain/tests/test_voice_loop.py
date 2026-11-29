"""End-to-end unit tests for run_voice (wait-for-command + beep, single-breath, non-wake)."""

from __future__ import annotations

import asyncio
import time

import numpy as np
import pytest

from khaos_brain.audio.stt import CONFIRM_HOTWORDS, CONFIRM_PROMPT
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
        "Hey KhaOS.",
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
