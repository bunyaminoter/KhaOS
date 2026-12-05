"""Tests for WAV serialization and WakeAckSpeaker."""

from __future__ import annotations

import io
import wave

import numpy as np

from khaos_brain.audio.tts import (
    EdgeTTS,
    NullTTS,
    WakeAckSpeaker,
    normalize_tts_pitch,
    normalize_tts_rate,
    pcm_to_wav_bytes,
    trim_pcm_silence,
)


def test_trim_pcm_silence_removes_leading_and_trailing_silence() -> None:
    lead = np.zeros(12000, dtype=np.int16)
    speech = np.full(6000, 1500, dtype=np.int16)
    tail = np.zeros(24000, dtype=np.int16)
    trimmed = trim_pcm_silence(np.concatenate([lead, speech, tail]), pad_samples=1200)
    assert trimmed.size == 1200 + 6000 + 1200


def test_pcm_to_wav_bytes_produces_valid_wave_header() -> None:
    samples = np.array([0, 1000, -1000, 32767, -32768], dtype=np.int16)
    wav_bytes = pcm_to_wav_bytes(samples, sample_rate=24000)

    assert wav_bytes[:4] == b"RIFF"
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 24000
        assert wf.getnframes() == 5


async def test_wake_ack_speaker_skips_null_tts(capsys) -> None:
    speaker = WakeAckSpeaker(NullTTS(), "Efendim?")
    await speaker.prepare()
    await speaker.ack()
    captured = capsys.readouterr()
    assert captured.out == ""


async def test_edge_tts_retries_and_uses_offline_fallback(monkeypatch) -> None:
    attempts = 0

    async def fake_stream_flaky(self, text: str) -> bytes:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise TimeoutError("transient timeout")
        return b"mp3-ok"

    monkeypatch.setattr(EdgeTTS, "_stream_mp3_once", fake_stream_flaky)
    tts = EdgeTTS()
    res = await tts.synthesize_mp3("Merhaba", retries=2)
    assert res == b"mp3-ok"
    assert attempts == 2

    offline_calls: list[str] = []

    async def fake_stream_always_fail(self, text: str) -> bytes:
        raise TimeoutError("offline")

    monkeypatch.setattr(EdgeTTS, "_stream_mp3_once", fake_stream_always_fail)
    tts_off = EdgeTTS(offline_fallback=lambda txt: offline_calls.append(txt) or True)
    await tts_off.say("Bağlantı yok")
    assert offline_calls == ["Bağlantı yok"]


async def test_edge_tts_normalizes_and_forwards_pitch_and_rate(monkeypatch) -> None:
    import edge_tts

    assert normalize_tts_pitch("-14") == "-14Hz"
    assert normalize_tts_pitch("-99Hz") == "-25Hz"
    assert normalize_tts_pitch("bad") == "+0Hz"
    assert normalize_tts_rate(12) == "+12%"
    assert normalize_tts_rate("-60%") == "-25%"

    captured: list[dict[str, str]] = []

    class _FakeCommunicate:
        def __init__(self, text: str, voice: str, *, pitch: str = "+0Hz", rate: str = "+0%") -> None:
            captured.append({"text": text, "voice": voice, "pitch": pitch, "rate": rate})

        async def stream(self):
            yield {"type": "audio", "data": b"fake-mp3"}

    monkeypatch.setattr(edge_tts, "Communicate", _FakeCommunicate)
    tts = EdgeTTS(voice="tr-TR-AhmetNeural", pitch="-14Hz", rate="-6%")
    audio = await tts.synthesize_mp3("Merhaba")
    assert audio == b"fake-mp3"
    assert captured == [
        {"text": "Merhaba", "voice": "tr-TR-AhmetNeural", "pitch": "-14Hz", "rate": "-6%"}
    ]
