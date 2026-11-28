"""Wake-word detection (openWakeWord ONNX + Whisper phrase matching)."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from khaos_brain.agent import turkish_lower

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[^\W_]+")


def match_wake_phrase(text: str, phrases: Sequence[str]) -> tuple[bool, str]:
    """Match one or more leading wake phrases and return (matched, remaining_command)."""
    if not text.strip() or not phrases:
        return False, ""

    normalized_phrases = sorted(
        (
            [turkish_lower(m.group()) for m in _WORD_RE.finditer(phrase)]
            for phrase in phrases
        ),
        key=len,
        reverse=True,
    )

    matched_any = False
    current = text
    while current.strip():
        spans = [
            (turkish_lower(match.group()), match.start(), match.end())
            for match in _WORD_RE.finditer(current)
        ]
        if not spans:
            break

        tokens = [tok for tok, _, _ in spans]
        offsets = (0,) if matched_any else (0, 1)
        step_matched = False

        for offset in offsets:
            if offset >= len(tokens):
                continue
            for p_tokens in normalized_phrases:
                if not p_tokens:
                    continue
                end_tok = offset + len(p_tokens)
                if end_tok <= len(tokens) and tokens[offset:end_tok] == p_tokens:
                    cut_pos = spans[end_tok - 1][2]
                    current = current[cut_pos:].lstrip(" ,.!?:;-\"'")
                    if not current.strip(" ,.!?:;-\"'"):
                        current = ""
                    matched_any = True
                    step_matched = True
                    break
            if step_matched:
                break

        if not step_matched:
            break

    return (True, current) if matched_any else (False, "")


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
