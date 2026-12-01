"""Tests for Whisper hallucination filtering."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from khaos_brain.audio.stt import CONFIRM_HOTWORDS, CONFIRM_PROMPT, WhisperSTT, is_hallucination
from khaos_brain.config import BrainSettings


def test_is_hallucination_filters_known_phrases() -> None:
    assert is_hallucination("İzlediğiniz için teşekkür ederim.") is True
    assert is_hallucination("  Thank you for watching! ") is True
    assert is_hallucination("Abone olmayı unutmayın") is True
    assert is_hallucination("Altyazı M.K.") is True
    assert is_hallucination("Altyazı M. K.") is True
    assert is_hallucination("WhatsApp aç") is False
    assert is_hallucination("Ses seviyesi kaç?") is False


async def test_whisper_stt_forces_turkish_temperature_zero_and_hotwords() -> None:
    captured: list[dict] = []

    class _FakeModel:
        def transcribe(self, audio, **kwargs):
            captured.append(dict(kwargs))
            return [SimpleNamespace(text="Onaylıyorum.")], None

    stt = WhisperSTT(BrainSettings(language="tr", stt_beam_size=3))
    stt._model = _FakeModel()

    audio = np.ones(1600, dtype=np.int16) * 500
    text = await stt.transcribe(
        audio,
        initial_prompt=CONFIRM_PROMPT,
        vad_filter=False,
        hotwords=CONFIRM_HOTWORDS,
    )

    assert text == "Onaylıyorum."
    assert len(captured) == 1
    assert captured[0]["language"] == "tr"
    assert captured[0]["task"] == "transcribe"
    assert captured[0]["temperature"] == 0.0
    assert captured[0]["initial_prompt"] == CONFIRM_PROMPT
    assert captured[0]["hotwords"] == CONFIRM_HOTWORDS
    assert captured[0]["vad_filter"] is False


async def test_whisper_stt_filters_low_confidence_segments() -> None:
    def _stt_with_segments(*segs):
        class _FakeModel:
            def transcribe(self, audio, **kwargs):
                return list(segs), None

        stt = WhisperSTT(BrainSettings(language="tr", stt_beam_size=3))
        stt._model = _FakeModel()
        return stt

    audio = np.ones(1600, dtype=np.int16) * 500

    # High no_speech_prob + low avg_logprob -> filtered
    stt1 = _stt_with_segments(
        SimpleNamespace(text="what are you going to do?", no_speech_prob=0.82, avg_logprob=-1.05, compression_ratio=1.2)
    )
    assert await stt1.transcribe(audio, vad_filter=False) == ""

    # Extremely low avg_logprob -> filtered
    stt2 = _stt_with_segments(
        SimpleNamespace(text="Hey KhaOS.", no_speech_prob=0.3, avg_logprob=-1.45, compression_ratio=1.2)
    )
    assert await stt2.transcribe(audio, vad_filter=False) == ""

    # High compression_ratio repetition -> filtered
    stt3 = _stt_with_segments(
        SimpleNamespace(text="KhaOS KhaOS KhaOS KhaOS", no_speech_prob=0.1, avg_logprob=-0.4, compression_ratio=2.8)
    )
    assert await stt3.transcribe(audio, vad_filter=False) == ""

    # Normal / moderately quiet speech -> preserved
    stt4 = _stt_with_segments(
        SimpleNamespace(text="YouTube'u aç.", no_speech_prob=0.25, avg_logprob=-0.65, compression_ratio=1.3)
    )
    assert await stt4.transcribe(audio, vad_filter=False) == "YouTube'u aç."


def test_normalize_speech_audio_boosts_quiet_speech_and_keeps_silence() -> None:
    from khaos_brain.audio.stt import normalize_speech_audio

    silence = np.zeros(1600, dtype=np.int16)
    assert float(np.max(np.abs(normalize_speech_audio(silence)))) == 0.0

    # Quiet laptop mic speech around peak=2500 (~0.076 float32) gets boosted cleanly
    t = np.arange(1600, dtype=np.float32) / 16000.0
    quiet = (2500.0 * np.sin(2.0 * np.pi * 300.0 * t)).astype(np.int16)
    normed = normalize_speech_audio(quiet)
    peak = float(np.max(np.abs(normed)))
    assert 0.25 < peak <= 0.70
