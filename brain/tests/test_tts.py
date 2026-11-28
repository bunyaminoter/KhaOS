"""Tests for WAV serialization and WakeAckSpeaker."""

from __future__ import annotations

import io
import wave

import numpy as np

from khaos_brain.audio.tts import NullTTS, WakeAckSpeaker, pcm_to_wav_bytes, trim_pcm_silence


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
