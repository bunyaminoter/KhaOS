"""Text-to-speech backends (Edge-TTS with retry + Windows SAPI fallback, WakeAckSpeaker, NullTTS)."""

from __future__ import annotations

import asyncio
import io
import logging
import sys
import wave
from collections.abc import Callable
from typing import Protocol

import numpy as np

logger = logging.getLogger(__name__)


class TTSBackend(Protocol):
    """Speech synthesis interface."""

    async def say(self, text: str) -> None:
        ...


class NullTTS:
    """Silent/console fallback TTS backend."""

    async def say(self, text: str) -> None:
        print(f"🤖 KhaOS: {text}", flush=True)


class WindowsSapiTTS:
    """Instant offline Windows SAPI5 speech synthesis backend."""

    def __init__(self, *, speak_fn: Callable[[str], bool] | None = None) -> None:
        self._speak = speak_fn or speak_offline_windows_sync

    async def say(self, text: str) -> None:
        if not text.strip():
            return
        await asyncio.to_thread(self._speak, text)


def decode_mp3_to_pcm(mp3_bytes: bytes, sample_rate: int = 24000) -> np.ndarray:
    """Decode MP3 bytes into mono int16 PCM samples."""
    import miniaudio

    decoded = miniaudio.decode(
        mp3_bytes,
        output_format=miniaudio.SampleFormat.SIGNED16,
        nchannels=1,
        sample_rate=sample_rate,
    )
    return np.frombuffer(decoded.samples, dtype=np.int16).copy()


def trim_pcm_silence(
    samples: np.ndarray,
    *,
    threshold: int = 250,
    pad_samples: int = 1200,
) -> np.ndarray:
    """Trim leading and trailing silence from int16 PCM while leaving a short pad."""
    arr = np.asarray(samples, dtype=np.int16).ravel()
    if arr.size == 0:
        return arr
    active = np.flatnonzero(np.abs(arr.astype(np.int32)) >= threshold)
    if active.size == 0:
        return arr
    start = max(0, int(active[0]) - pad_samples)
    end = min(arr.size, int(active[-1]) + 1 + pad_samples)
    return arr[start:end].copy()


def pcm_to_wav_bytes(samples: np.ndarray, sample_rate: int = 24000) -> bytes:
    """Wrap mono int16 PCM samples into an in-memory RIFF/WAVE payload."""
    arr = np.asarray(samples, dtype=np.int16).ravel()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(arr.tobytes())
    return buf.getvalue()


def play_pcm_sync(samples: np.ndarray, sample_rate: int = 24000) -> None:
    """Play mono int16 PCM audio without blocking PortAudio InputStream on Windows."""
    if samples.size == 0:
        return
    if sys.platform == "win32":
        import winsound

        wav_bytes = pcm_to_wav_bytes(samples, sample_rate=sample_rate)
        winsound.PlaySound(wav_bytes, winsound.SND_MEMORY)
        return

    import sounddevice as sd

    sd.play(samples, sample_rate)
    sd.wait()


def speak_offline_windows_sync(text: str) -> bool:
    """Offline Windows SAPI speech fallback when Edge-TTS is unreachable."""
    if sys.platform != "win32" or not text.strip():
        return False
    try:
        import comtypes
        import comtypes.client

        comtypes.CoInitialize()
        try:
            voice = comtypes.client.CreateObject("SAPI.SpVoice")
            voice.Speak(text)
            return True
        finally:
            comtypes.CoUninitialize()
    except Exception as exc:
        logger.debug("Offline SAPI fallback failed: %s", exc)
        return False


def _parse_clamped_int(value: str | int | None, suffix: str, *, lo: int = -25, hi: int = 25) -> str:
    if value is None:
        return f"+0{suffix}"
    if isinstance(value, int):
        n = max(lo, min(hi, value))
        return f"{n:+d}{suffix}"
    raw = str(value).strip()
    if raw.lower().endswith(suffix.lower()):
        raw = raw[: -len(suffix)].strip()
    try:
        n = max(lo, min(hi, int(raw)))
    except ValueError:
        return f"+0{suffix}"
    return f"{n:+d}{suffix}"


def normalize_tts_pitch(value: str | int | None) -> str:
    """Normalize EdgeTTS pitch string into a clamped '±NHz' value."""
    return _parse_clamped_int(value, "Hz", lo=-25, hi=25)


def normalize_tts_rate(value: str | int | None) -> str:
    """Normalize EdgeTTS speaking rate string into a clamped '±N%' value."""
    return _parse_clamped_int(value, "%", lo=-25, hi=25)


class EdgeTTS:
    """Natural Turkish TTS via Microsoft Edge online neural voices with retry & offline fallback."""

    def __init__(
        self,
        voice: str = "tr-TR-EmelNeural",
        *,
        pitch: str | int = "+0Hz",
        rate: str | int = "+0%",
        offline_fallback: Callable[[str], bool] | None = None,
    ) -> None:
        self.voice = voice
        self.pitch = normalize_tts_pitch(pitch)
        self.rate = normalize_tts_rate(rate)
        self._offline_fallback = offline_fallback or speak_offline_windows_sync

    async def _stream_mp3_once(self, text: str) -> bytes:
        import edge_tts

        communicate = edge_tts.Communicate(
            text,
            self.voice,
            pitch=self.pitch,
            rate=self.rate,
        )
        chunks = bytearray()
        async for item in communicate.stream():
            if item.get("type") == "audio":
                chunks.extend(item["data"])
        if not chunks:
            raise RuntimeError("No audio was received from EdgeTTS")
        return bytes(chunks)

    async def synthesize_mp3(self, text: str, *, retries: int = 3) -> bytes:
        """Synthesize text into MP3 bytes using edge-tts, retrying transient errors."""
        last_exc: Exception | None = None
        for attempt in range(max(1, retries)):
            try:
                return await self._stream_mp3_once(text)
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < retries:
                    await asyncio.sleep(0.35)
        assert last_exc is not None
        raise last_exc

    async def synthesize_pcm(self, text: str, sample_rate: int = 24000) -> np.ndarray:
        """Synthesize text directly into mono int16 PCM samples."""
        mp3_bytes = await self.synthesize_mp3(text)
        if not mp3_bytes:
            return np.zeros(0, dtype=np.int16)
        return await asyncio.to_thread(decode_mp3_to_pcm, mp3_bytes, sample_rate)

    async def say(self, text: str) -> None:
        """Synthesize text and play audio, falling back to offline SAPI on network failure."""
        if not text.strip():
            return
        try:
            pcm = await self.synthesize_pcm(text, sample_rate=24000)
            pcm = trim_pcm_silence(pcm)
            if pcm.size == 0:
                return
            await asyncio.to_thread(play_pcm_sync, pcm, 24000)
        except Exception as exc:
            logger.warning("EdgeTTS oynatma hatası (%s); çevrimdışı SAPI deneniyor.", exc)
            await asyncio.to_thread(self._offline_fallback, text)


class WakeAckSpeaker:
    """Pre-caches a short wake acknowledgment (e.g. 'Efendim?') for instant playback."""

    def __init__(self, tts: TTSBackend, phrase: str = "Efendim?") -> None:
        self._tts = tts
        self.phrase = phrase.strip()
        self._pcm: np.ndarray | None = None

    async def prepare(self) -> None:
        """Synthesize and cache the wake phrase once at startup when EdgeTTS is active."""
        if not self.phrase or not isinstance(self._tts, EdgeTTS):
            return
        try:
            pcm = await self._tts.synthesize_pcm(self.phrase, sample_rate=24000)
            trimmed = trim_pcm_silence(pcm)
            if trimmed.size > 0:
                self._pcm = trimmed
                logger.info(
                    "Wake ack audio cached (%r, %.2fs / %d samples)",
                    self.phrase,
                    trimmed.size / 24000.0,
                    trimmed.size,
                )
        except Exception as exc:
            logger.warning("Wake ack önbellekleme hatası (%s); canlı TTS denenecek.", exc)

    async def ack(self) -> None:
        """Play the cached acknowledgment instantly (or skip silently on NullTTS)."""
        if not self.phrase:
            return
        if isinstance(self._tts, NullTTS):
            return
        if self._pcm is not None:
            try:
                await asyncio.to_thread(play_pcm_sync, self._pcm, 24000)
                return
            except Exception as exc:
                logger.warning("Wake ack ses oynatma hatası: %s", exc)
        await self._tts.say(self.phrase)
