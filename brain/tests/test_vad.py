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

    assert det.threshold == 240.0
    assert det.finished is True
    assert det.got_speech is True


def test_vad_hysteresis_does_not_cut_off_soft_trailing_syllables() -> None:
    # Simulate background noise ~220 RMS (onset threshold ~484), loud wake start, then softer trailing words (~350 RMS)
    det = EndpointDetector(silence_ms=500, max_s=5.0, min_speech_ms=240)
    ambient = _sine_frames(3, amp=310)      # RMS ~219 -> noise_floor ~219, onset threshold ~482, sustain ~317
    loud_start = _sine_frames(4, amp=1800)  # "Hey KhaOS YouTube" (RMS ~1272)
    brief_pause = _silence(4)               # 320 ms natural word gap (< 500 ms)
    soft_tail = _sine_frames(5, amp=520)    # "'u kapat" (RMS ~367: below onset 482, above sustain 317!)
    end_silence = _silence(8)               # 640 ms end silence

    sequence = ambient + loud_start + brief_pause + soft_tail + end_silence
    stopped_idx = None
    for idx, frame in enumerate(sequence):
        if det.feed(frame):
            stopped_idx = idx
            break

    assert det.got_speech is True
    # Must NOT cut off before soft_tail finishes (index >= 3 + 4 + 4 + 5 = 16)
    assert stopped_idx is not None and stopped_idx >= 16
