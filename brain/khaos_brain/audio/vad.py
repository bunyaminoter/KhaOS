"""Energy-based speech endpoint detector using pure NumPy."""

from __future__ import annotations

import numpy as np


class EndpointDetector:
    """Detect speech onset and trailing silence on fixed-size int16 PCM frames."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        frame_samples: int = 1280,
        silence_ms: int = 800,
        max_s: float = 10.0,
        min_speech_ms: int = 300,
        no_speech_timeout_s: float = 5.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.frame_samples = frame_samples
        self.silence_ms = silence_ms
        self.max_s = max_s
        self.min_speech_ms = min_speech_ms
        self.no_speech_timeout_s = no_speech_timeout_s

        self._frame_ms = (frame_samples / sample_rate) * 1000.0
        self._calib_target = max(1, round(300.0 / self._frame_ms))
        self._noise_samples: list[float] = []
        self._noise_floor: float = 100.0
        self._frames: list[np.ndarray] = []

        self._speech_started = False
        self._speech_ms = 0.0
        self._silence_ms = 0.0
        self._total_ms = 0.0
        self.got_speech = False
        self.finished = False

    @property
    def threshold(self) -> float:
        """Current RMS speech onset detection threshold."""
        return min(max(self._noise_floor * 2.2, 240.0), 700.0)

    @property
    def sustain_threshold(self) -> float:
        """Lower hysteresis RMS threshold to keep active speech from cutting off on soft syllables."""
        return min(max(self._noise_floor * 1.45, 160.0), 380.0)

    def feed(self, frame: np.ndarray) -> bool:
        """Process one int16 PCM frame; return True when utterance recording ends."""
        if self.finished:
            return True

        arr = np.asarray(frame, dtype=np.int16).ravel()
        self._frames.append(arr)
        self._total_ms += self._frame_ms

        rms = float(np.sqrt(np.mean(arr.astype(np.float32) ** 2))) if arr.size else 0.0

        if not self._speech_started and len(self._noise_samples) < self._calib_target:
            # Avoid corrupting initial noise floor if speech begins immediately
            if rms < 300.0:
                self._noise_samples.append(rms)
                self._noise_floor = float(np.median(self._noise_samples))

        cutoff = self.sustain_threshold if self._speech_started else self.threshold
        active = rms >= cutoff
        if active:
            self._speech_started = True
            self._speech_ms += self._frame_ms
            self._silence_ms = 0.0
        elif self._speech_started:
            self._silence_ms += self._frame_ms
            if self._silence_ms >= self.silence_ms:
                if self._speech_ms >= self.min_speech_ms:
                    self.got_speech = True
                    self.finished = True
                    return True
                # Brief transient noise; reset speech counters and keep waiting
                self._speech_started = False
                self._speech_ms = 0.0
                self._silence_ms = 0.0

        if self._total_ms >= self.max_s * 1000.0:
            self.got_speech = self._speech_ms >= self.min_speech_ms
            self.finished = True
            return True

        if not self._speech_started and self._total_ms >= self.no_speech_timeout_s * 1000.0:
            self.got_speech = False
            self.finished = True
            return True

        return False

    def audio(self) -> np.ndarray:
        """Return concatenated int16 audio captured so far."""
        if not self._frames:
            return np.zeros(0, dtype=np.int16)
        return np.concatenate(self._frames).astype(np.int16, copy=False)
