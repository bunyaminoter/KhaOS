"""Tests for pure-NumPy energy-based EndpointDetector."""

from __future__ import annotations

import numpy as np

from khaos_brain.audio.vad import EndpointDetector


def _silence(frames: int, frame_samples: int = 1280) -> list[np.ndarray]:
    return [np.zeros(frame_samples, dtype=np.int16) for _ in range(frames)]


def _sine_frames(frames: int, amp: int = 4000, frame_samples: int = 1280) -> list[np.ndarray]:
    t = np.arange(frame_samples, dtype=np.float32) / 16000.0
    wave = (amp * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.int16)
    return [wave.copy() for _ in range(frames)]


def test_vad_detects_speech_followed_by_silence() -> None:
    det = EndpointDetector(silence_ms=400, max_s=5.0, min_speech_ms=240)
    sequence = _silence(5) + _sine_frames(6) + _silence(10)

    stopped_at = None
    for idx, frame in enumerate(sequence):
        if det.feed(frame):
            stopped_at = idx
            break

    assert stopped_at is not None
    assert det.finished is True
    assert det.got_speech is True
    assert det.audio().dtype == np.int16
    assert det.audio().size > 0


def test_vad_times_out_when_only_silence() -> None:
    det = EndpointDetector(silence_ms=400, max_s=5.0, no_speech_timeout_s=1.0)
    for frame in _silence(20):
        if det.feed(frame):
            break

    assert det.finished is True
    assert det.got_speech is False


def test_vad_stops_at_max_duration() -> None:
    det = EndpointDetector(silence_ms=800, max_s=1.0, min_speech_ms=240)
    for frame in _silence(4) + _sine_frames(20):
        if det.feed(frame):
            break

    assert det.finished is True
    assert det.got_speech is True
    assert det.audio().size <= 16000 + 1280


def test_vad_immediate_speech_does_not_corrupt_noise_floor() -> None:
    det = EndpointDetector(silence_ms=400, max_s=5.0, min_speech_ms=240)
    sequence = _sine_frames(6) + _silence(10)

    for frame in sequence:
        if det.feed(frame):
            break

    assert det.threshold == 300.0
    assert det.finished is True
    assert det.got_speech is True
