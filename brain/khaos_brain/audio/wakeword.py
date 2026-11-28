"""Wake-word detection using openWakeWord ONNX inference."""

from __future__ import annotations

import logging
import time
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)


class WakeWordDetector:
    """Detect wake-word triggers from 16 kHz int16 frames (80 ms / 1280 samples)."""

    def __init__(
        self,
        model: str = "hey_jarvis",
        threshold: float = 0.5,
        *,
        cooldown_s: float = 1.0,
    ) -> None:
        from openwakeword.model import Model
        from openwakeword.utils import download_models

        self._threshold = threshold
        self._cooldown_s = cooldown_s
        self._cooldown_until = 0.0

        model_path = Path(model)
        if model.lower().endswith(".onnx") or model_path.exists():
            if not model_path.exists():
                raise FileNotFoundError(f"Wake-word ONNX model not found: {model}")
            wakeword_models = [str(model_path)]
        else:
            try:
                download_models(model_names=[model])
            except TypeError:
                download_models()
            wakeword_models = [model]

        self._model = Model(wakeword_models=wakeword_models, inference_framework="onnx")
        logger.info("WakeWordDetector ready (model=%s, threshold=%.2f)", model, threshold)

    def process(self, frame_int16: np.ndarray) -> bool:
        """Feed an int16 frame and return True if wake-word threshold was met."""
        now = time.monotonic()
        if now < self._cooldown_until:
            return False

        scores = self._model.predict(frame_int16)
        if any(float(score) >= self._threshold for score in scores.values()):
            self._model.reset()
            self._cooldown_until = now + self._cooldown_s
            return True
        return False
