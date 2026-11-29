"""Thread-safe live voice assistant state and structured event/error tracker."""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Literal

VoicePhase = Literal["idle", "wake", "listening", "thinking", "speaking", "confirming", "error"]


class VoiceStateTracker:
    """Tracks live voice loop phase, audio level, transcript events, and recent errors."""

    def __init__(self, *, model: str = "", stt_device: str = "") -> None:
        self._lock = threading.RLock()
        self.phase: VoicePhase = "idle"
        self.detail: str = "Başlatılıyor..."
        self.audio_level: float = 0.0
        self.pending_confirmation: str | None = None
        self.last_user_text: str = ""
        self.last_reply_text: str = ""
        self.last_error: str = ""
        self.stt_device: str = stt_device
        self.model: str = model
        self.updated_at: float = time.time()
        self.events: deque[dict[str, Any]] = deque(maxlen=150)
        self.errors: deque[dict[str, Any]] = deque(maxlen=100)
        self._tts_active: bool = False
        self._last_tts_end_monotonic: float = 0.0

    def begin_tts(self) -> None:
        with self._lock:
            self._tts_active = True

    def end_tts(self) -> None:
        with self._lock:
            self._tts_active = False
            self._last_tts_end_monotonic = time.monotonic()

    def is_tts_muted(self, cooldown_s: float = 1.2) -> bool:
        with self._lock:
            if self._tts_active:
                return True
            if self._last_tts_end_monotonic <= 0.0:
                return False
            return (time.monotonic() - self._last_tts_end_monotonic) < cooldown_s

    def set_phase(
        self,
        phase: VoicePhase,
        *,
        detail: str = "",
        user_text: str | None = None,
        reply_text: str | None = None,
        pending: str | None = None,
    ) -> None:
        with self._lock:
            self.phase = phase
            self.detail = detail
            self.pending_confirmation = pending
            if user_text is not None:
                self.last_user_text = user_text
            if reply_text is not None:
                self.last_reply_text = reply_text
            self.updated_at = time.time()

    def set_audio_level(self, level: float) -> None:
        clamped = max(0.0, min(1.0, float(level)))
        with self._lock:
            self.audio_level = round(clamped, 3)

    def add_event(self, kind: str, text: str, level: str = "INFO") -> None:
        with self._lock:
            self.events.append(
                {
                    "ts": time.time(),
                    "kind": kind,
                    "level": level,
                    "text": text,
                }
            )
            self.updated_at = time.time()

    def record_error(self, source: str, message: str) -> None:
        with self._lock:
            now = time.time()
            self.last_error = message
            self.errors.append(
                {
                    "ts": now,
                    "source": source,
                    "message": message,
                }
            )
            self.events.append(
                {
                    "ts": now,
                    "kind": "error",
                    "level": "ERROR",
                    "text": f"[{source}] {message}",
                }
            )
            self.updated_at = now

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "phase": self.phase,
                "detail": self.detail,
                "audio_level": self.audio_level,
                "pending_confirmation": self.pending_confirmation,
                "last_user_text": self.last_user_text,
                "last_reply_text": self.last_reply_text,
                "last_error": self.last_error,
                "stt_device": self.stt_device,
                "model": self.model,
                "updated_at": self.updated_at,
                "events": list(self.events),
                "errors": list(self.errors),
            }
