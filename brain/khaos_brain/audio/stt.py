"""Local Turkish/bilingual speech-to-text using faster-whisper with CUDA/CPU fallback."""

from __future__ import annotations

import asyncio
import logging
import re
import threading
from typing import Any

import numpy as np

from khaos_brain.agent import turkish_lower
from khaos_brain.audio.cuda_setup import add_nvidia_dll_dirs
from khaos_brain.config import BrainSettings

logger = logging.getLogger(__name__)

CONFIRM_PROMPT = "Evet, onaylıyorum, onayla, tamam, olur, hayır, iptal, vazgeç."
CONFIRM_HOTWORDS = "evet onaylıyorum onayla tamam olur hayır iptal vazgeç"
WAKE_PROMPT = (
    "Hey Kaos, Kaos. Merhaba, nasılsın, hava nasıl, yarın hava, WhatsApp aç, Spotify aç, "
    "YouTube'da aç, Visual Studio aç, Chrome aç, Google'da araştır, sesi yüzde."
)
WAKE_HOTWORDS = "Hey KhaOS, Hey Kaos"
SESSION_WAKE_HOTWORDS = "KhaOS, Kaos"

_HALLUCINATIONS = frozenset(
    {
        "izlediğiniz için teşekkür ederim",
        "izlediğiniz için teşekkürler",
        "abone olmayı unutmayın",
        "beğenmeyi unutmayın",
        "altyazı mk",
        "altyazı m k",
        "altyazı",
        "m k",
        "bir sonraki videoda görüşmek üzere",
        "kanalıma abone olmayı unutmayın",
        "thank you for watching",
        "thanks for watching",
        "subscribe",
    }
)


def is_hallucination(text: str) -> bool:
    """Return True if transcript matches a known Whisper silence/YouTube hallucination."""
    normalized = " ".join(re.findall(r"[^\W_]+", turkish_lower(text)))
    if normalized in _HALLUCINATIONS:
        return True
    compact = normalized.replace(" ", "")
    return compact in {"altyazımk", "mk"}


def _is_low_confidence_segment(seg: Any) -> bool:
    """Return True if Whisper segment confidence indicates ambient-noise hallucination."""
    no_speech_prob = getattr(seg, "no_speech_prob", None)
    avg_logprob = getattr(seg, "avg_logprob", None)
    compression_ratio = getattr(seg, "compression_ratio", None)
    if no_speech_prob is not None and avg_logprob is not None:
        if no_speech_prob > 0.70 and avg_logprob < -0.95:
            return True
    if avg_logprob is not None and avg_logprob < -1.35:
        return True
    if compression_ratio is not None and compression_ratio > 2.4:
        return True
    return False


def normalize_speech_audio(audio_int16: np.ndarray) -> np.ndarray:
    """Convert int16 PCM to float32 with DC-offset removal and gentle peak normalization."""
    audio_f32 = audio_int16.astype(np.float32) / 32768.0
    if audio_f32.size == 0:
        return audio_f32
    audio_f32 = audio_f32 - float(np.mean(audio_f32))
    peak = float(np.max(np.abs(audio_f32)))
    if 0.008 < peak < 0.55:
        gain = min(6.0, 0.70 / peak)
        audio_f32 = np.clip(audio_f32 * gain, -1.0, 1.0)
    return np.ascontiguousarray(audio_f32, dtype=np.float32)


class WhisperSTT:
    """Lazy-loading faster-whisper recognizer with automatic CPU fallback."""

    def __init__(self, settings: BrainSettings) -> None:
        self._settings = settings
        self._model: Any = None
        self._lock = threading.Lock()
        self.active_device: str | None = None

    def warmup(self) -> None:
        """Load the WhisperModel synchronously if not already loaded."""
        with self._lock:
            if self._model is not None:
                return

            add_nvidia_dll_dirs()
            from faster_whisper import WhisperModel

            device = self._settings.stt_device
            compute_type = self._settings.stt_compute_type
            model_name = self._settings.stt_model

            try:
                try:
                    self._model = WhisperModel(
                        model_name,
                        device=device,
                        compute_type=compute_type,
                        local_files_only=True,
                    )
                except Exception:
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
        vad_filter: bool = False,
        hotwords: str | None = None,
    ) -> str:
        self.warmup()
        with self._lock:
            assert self._model is not None
            if audio_int16.size == 0:
                return ""
            audio_f32 = normalize_speech_audio(audio_int16)
            lang = (self._settings.language or "").strip().lower()
            kwargs: dict[str, Any] = {
                "language": None if lang in {"", "auto"} else lang,
                "task": "transcribe",
                "temperature": 0.0,
                "beam_size": self._settings.stt_beam_size,
                "vad_filter": vad_filter,
                "condition_on_previous_text": False,
                "no_speech_threshold": 0.80,
            }
            if initial_prompt:
                kwargs["initial_prompt"] = initial_prompt
            if hotwords:
                kwargs["hotwords"] = hotwords
            try:
                segments, _ = self._model.transcribe(audio_f32, **kwargs)
            except Exception as exc:
                err_msg = str(exc)
                if ("448" in err_msg or "position" in err_msg.lower()) and (
                    "initial_prompt" in kwargs or "hotwords" in kwargs
                ):
                    logger.warning(
                        "Whisper prompt/hotwords exceeded position limit; retrying plain transcribe."
                    )
                    kwargs.pop("initial_prompt", None)
                    kwargs.pop("hotwords", None)
                    segments, _ = self._model.transcribe(audio_f32, **kwargs)
                else:
                    raise
            kept_texts: list[str] = []
            for seg in segments:
                seg_text = seg.text.strip()
                if not seg_text:
                    continue
                if _is_low_confidence_segment(seg):
                    logger.debug(
                        "Filtered low-confidence Whisper segment: %r (no_speech_prob=%s, avg_logprob=%s, compression_ratio=%s)",
                        seg_text,
                        getattr(seg, "no_speech_prob", None),
                        getattr(seg, "avg_logprob", None),
                        getattr(seg, "compression_ratio", None),
                    )
                    continue
                kept_texts.append(seg_text)
            text = " ".join(kept_texts).strip()
            if text and is_hallucination(text):
                logger.info("Filtered Whisper hallucination: %r", text)
                return ""
            return text

    async def transcribe(
        self,
        audio_int16: np.ndarray,
        *,
        initial_prompt: str | None = None,
        vad_filter: bool = False,
        hotwords: str | None = None,
    ) -> str:
        """Transcribe int16 16 kHz audio to text on a worker thread."""
        return await asyncio.to_thread(
            self._transcribe_sync,
            audio_int16,
            initial_prompt,
            vad_filter,
            hotwords,
        )
