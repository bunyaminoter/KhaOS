"""STT smoke test: synthesize 'Hey KhaOS' command with Edge-TTS and verify WhisperSTT + wake phrase."""

from __future__ import annotations

import asyncio
import sys
import time

import miniaudio
import numpy as np

from khaos_brain.audio.stt import WhisperSTT
from khaos_brain.audio.tts import EdgeTTS
from khaos_brain.audio.wakeword import match_wake_phrase
from khaos_brain.config import BrainSettings


async def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    phrase = "Hey KhaOS, ses seviyesini yüzde otuz yap"
    settings = BrainSettings()
    tts = EdgeTTS(voice=settings.tts_voice)

    print(f"Synthesizing phrase with Edge-TTS: {phrase!r}")
    mp3_bytes = await tts.synthesize_mp3(phrase)
    decoded = miniaudio.decode(
        mp3_bytes,
        output_format=miniaudio.SampleFormat.SIGNED16,
        nchannels=1,
        sample_rate=16000,
    )
    pcm = np.frombuffer(decoded.samples, dtype=np.int16)

    stt = WhisperSTT(settings)
    t0 = time.perf_counter()
    transcript = await stt.transcribe(pcm, initial_prompt="Hey KhaOS.")
    elapsed = time.perf_counter() - t0
    matched, remainder = match_wake_phrase(transcript, settings.wake_phrases)
    print(f"Device: {stt.active_device} | Elapsed: {elapsed:.2f}s")
    print(f"Transcript: {transcript!r}")
    print(f"Wake matched: {matched} | Remainder: {remainder!r}")
    assert matched, f"Wake phrase did not match transcript: {transcript!r}"


if __name__ == "__main__":
    asyncio.run(main())
