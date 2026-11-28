"""Text-to-speech backends (Edge-TTS + winsound/miniaudio playback, WakeAckSpeaker, and NullTTS)."""

from __future__ import annotations

import asyncio
import io
import logging
import sys
import wave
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


class EdgeTTS:
    """Natural Turkish TTS via Microsoft Edge online neural voices."""

    def __init__(self, voice: str = "tr-TR-EmelNeural") -> None:
        self.voice = voice

    async def synthesize_mp3(self, text: str) -> bytes:
        """Synthesize text into MP3 bytes using edge-tts."""
        import edge_tts

        communicate = edge_tts.Communicate(text, self.voice)
        chunks = bytearray()
        async for item in communicate.stream():
            if item.get("type") == "audio":
                chunks.extend(item["data"])
        return bytes(chunks)

    async def synthesize_pcm(self, text: str, sample_rate: int = 24000) -> np.ndarray:
        """Synthesize text directly into mono int16 PCM samples."""
        mp3_bytes = await self.synthesize_mp3(text)
        if not mp3_bytes:
            return np.zeros(0, dtype=np.int16)
        return await asyncio.to_thread(decode_mp3_to_pcm, mp3_bytes, sample_rate)

    async def say(self, text: str) -> None:
        """Synthesize text and play audio through the default output device."""
        if not text.strip():
            return
        try:
            pcm = await self.synthesize_pcm(text, sample_rate=24000)
            pcm = trim_pcm_silence(pcm)
            if pcm.size == 0:
                return
            await asyncio.to_thread(play_pcm_sync, pcm, 24000)
        except Exception as exc:
            logger.warning("EdgeTTS oynatma hatası (%s); metin çıktısıyla devam ediliyor.", exc)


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
