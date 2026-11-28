"""Local Turkish speech-to-text using faster-whisper with CUDA/CPU fallback."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import numpy as np

from khaos_brain.audio.cuda_setup import add_nvidia_dll_dirs
from khaos_brain.config import BrainSettings

logger = logging.getLogger(__name__)


class WhisperSTT:
    """Lazy-loading faster-whisper recognizer with automatic CPU fallback."""

    def __init__(self, settings: BrainSettings) -> None:
        self._settings = settings
        self._model: Any = None
        self.active_device: str | None = None

    def warmup(self) -> None:
        """Load the WhisperModel synchronously if not already loaded."""
        if self._model is not None:
            return

        add_nvidia_dll_dirs()
        from faster_whisper import WhisperModel

        device = self._settings.stt_device
        compute_type = self._settings.stt_compute_type
        model_name = self._settings.stt_model

        try:
            self._model = WhisperModel(model_name, device=device, compute_type=compute_type)
            self.active_device = device
            logger.info(
                "WhisperSTT loaded model=%s device=%s compute_type=%s",
                model_name,
                device,
                compute_type,
            )
        except Exception as exc:
            if device == "cpu":
                raise
            logger.warning(
                "CUDA STT başlatılamadı (%s); CPU int8 'small' modeline düşülüyor.",
                exc,
            )
            self._model = WhisperModel("small", device="cpu", compute_type="int8")
            self.active_device = "cpu"

    def _transcribe_sync(
        self,
        audio_int16: np.ndarray,
        initial_prompt: str | None = None,
    ) -> str:
        self.warmup()
        assert self._model is not None
        if audio_int16.size == 0:
            return ""
        audio_f32 = audio_int16.astype(np.float32) / 32768.0
        kwargs: dict[str, Any] = {
            "language": self._settings.language,
            "beam_size": 1,
            "vad_filter": True,
        }
        if initial_prompt:
            kwargs["initial_prompt"] = initial_prompt
        segments, _ = self._model.transcribe(audio_f32, **kwargs)
        return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()

    async def transcribe(
        self,
        audio_int16: np.ndarray,
        *,
        initial_prompt: str | None = None,
    ) -> str:
        """Transcribe int16 16 kHz audio to text on a worker thread."""
        return await asyncio.to_thread(self._transcribe_sync, audio_int16, initial_prompt)
