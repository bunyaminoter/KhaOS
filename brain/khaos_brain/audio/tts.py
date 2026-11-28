"""Text-to-speech backends (Edge-TTS + miniaudio playback, and NullTTS fallback)."""

from __future__ import annotations

import asyncio
import logging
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


def _decode_and_play_sync(mp3_bytes: bytes) -> None:
    import miniaudio
    import sounddevice as sd

    decoded = miniaudio.decode(
        mp3_bytes,
        output_format=miniaudio.SampleFormat.SIGNED16,
        nchannels=1,
        sample_rate=24000,
    )
    samples = np.frombuffer(decoded.samples, dtype=np.int16)
    sd.play(samples, 24000)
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

    async def say(self, text: str) -> None:
        """Synthesize text and play audio through the default output device."""
        if not text.strip():
            return
        try:
            mp3_bytes = await self.synthesize_mp3(text)
            if not mp3_bytes:
                return
            await asyncio.to_thread(_decode_and_play_sync, mp3_bytes)
        except Exception as exc:
            logger.warning("EdgeTTS oynatma hatası (%s); metin çıktısıyla devam ediliyor.", exc)
