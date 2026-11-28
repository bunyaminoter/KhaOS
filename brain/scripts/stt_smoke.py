"""STT smoke test: verify both wait-for-command ('Hey KhaOS') and single-breath command."""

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


async def _run_case(tts: EdgeTTS, stt: WhisperSTT, settings: BrainSettings, phrase: str) -> tuple[bool, str]:
    print(f"Synthesizing phrase with Edge-TTS: {phrase!r}")
    mp3_bytes = await tts.synthesize_mp3(phrase)
    decoded = miniaudio.decode(
        mp3_bytes,
        output_format=miniaudio.SampleFormat.SIGNED16,
        nchannels=1,
        sample_rate=16000,
    )
    pcm = np.frombuffer(decoded.samples, dtype=np.int16)

    t0 = time.perf_counter()
    transcript = await stt.transcribe(pcm, initial_prompt="Hey KhaOS.")
    elapsed = time.perf_counter() - t0
    matched, remainder = match_wake_phrase(transcript, settings.wake_phrases)
    print(f"Device: {stt.active_device} | Elapsed: {elapsed:.2f}s")
    print(f"Transcript: {transcript!r}")
    print(f"Wake matched: {matched} | Remainder: {remainder!r}")
    return matched, remainder


async def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    settings = BrainSettings()
    tts = EdgeTTS(voice=settings.tts_voice)
    stt = WhisperSTT(settings)

    # Case 1: Wake phrase alone (beklemeli komut)
    matched1, rem1 = await _run_case(tts, stt, settings, "Hey KhaOS")
    assert matched1 and rem1 == "", f"Expected empty remainder for wake-only, got {matched1}, {rem1!r}"

    # Case 2: Wake phrase + command in one breath
    matched2, rem2 = await _run_case(tts, stt, settings, "Hey KhaOS, ses seviyesini yüzde otuz yap")
    assert matched2 and rem2, f"Expected non-empty remainder, got {matched2}, {rem2!r}"


if __name__ == "__main__":
    asyncio.run(main())
