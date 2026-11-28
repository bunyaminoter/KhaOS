"""Voice interaction loop: wake-word / push-to-talk -> VAD -> STT -> Agent -> TTS."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

import numpy as np

from khaos_brain.agent import Agent
from khaos_brain.audio.mic import MicStream
from khaos_brain.audio.stt import WhisperSTT
from khaos_brain.audio.tts import NullTTS, TTSBackend
from khaos_brain.audio.vad import EndpointDetector
from khaos_brain.audio.wakeword import WakeWordDetector
from khaos_brain.config import BrainSettings

logger = logging.getLogger(__name__)


def _play_beep_sync() -> None:
    try:
        import sounddevice as sd

        sample_rate = 24000
        duration_s = 0.12
        t = np.linspace(0.0, duration_s, int(sample_rate * duration_s), endpoint=False)
        tone = (0.15 * np.sin(2.0 * np.pi * 880.0 * t)).astype(np.float32)
        sd.play(tone, sample_rate)
        sd.wait()
    except Exception as exc:
        logger.debug("Beep playback skipped: %s", exc)


async def run_voice(
    agent: Agent,
    settings: BrainSettings,
    *,
    use_wake: bool = True,
    use_ptt: bool = True,
    tts: TTSBackend | None = None,
) -> None:
    """Run the continuous voice assistant loop until cancelled/interrupted."""
    active_tts: TTSBackend = tts or NullTTS()
    stt = WhisperSTT(settings)
    print("Whisper modeli hazırlanıyor...", flush=True)
    await asyncio.to_thread(stt.warmup)
    print(f"STT hazır (cihaz={stt.active_device}).", flush=True)

    wake_detector: WakeWordDetector | None = None
    if use_wake:
        try:
            wake_detector = await asyncio.to_thread(
                WakeWordDetector,
                settings.wake_word_model,
                settings.wake_threshold,
            )
        except Exception as exc:
            logger.warning("Wake-word başlatılamadı (%s); devre dışı bırakılıyor.", exc)
            wake_detector = None

    loop = asyncio.get_running_loop()
    ptt_event = asyncio.Event()
    hotkey_listener: Any = None

    if use_ptt:
        try:
            from pynput import keyboard

            def _on_ptt() -> None:
                loop.call_soon_threadsafe(ptt_event.set)

            hotkey_listener = keyboard.GlobalHotKeys({settings.ptt_hotkey: _on_ptt})
            hotkey_listener.start()
            logger.info("Push-to-talk hotkey active: %s", settings.ptt_hotkey)
        except Exception as exc:
            logger.warning("Push-to-talk kısayolu başlatılamadı (%s).", exc)
            hotkey_listener = None

    triggers: list[str] = []
    if wake_detector is not None:
        triggers.append(f"wake-word ({settings.wake_word_model})")
    if hotkey_listener is not None:
        triggers.append(f"PTT ({settings.ptt_hotkey})")
    if not triggers:
        raise RuntimeError(
            "Ne wake-word ne de push-to-talk başlatılabildi. --text modunu kullanabilirsiniz."
        )
    print(f"KhaOS Brain dinlemede [{', '.join(triggers)}]. Çıkış için Ctrl+C.", flush=True)

    try:
        async with MicStream(device=settings.mic_device) as mic:
            while True:
                triggered = False
                while not triggered:
                    if ptt_event.is_set():
                        ptt_event.clear()
                        triggered = True
                        break

                    try:
                        frame = await asyncio.wait_for(mic.read(), timeout=0.1)
                    except TimeoutError:
                        continue

                    if wake_detector is not None and wake_detector.process(frame):
                        triggered = True

                await asyncio.to_thread(_play_beep_sync)
                mic.drain()

                detector = EndpointDetector(
                    silence_ms=settings.silence_ms,
                    max_s=settings.max_record_s,
                )
                while not detector.finished:
                    frame = await mic.read()
                    detector.feed(frame)

                if not detector.got_speech:
                    ptt_event.clear()
                    continue

                text = await stt.transcribe(detector.audio())
                if not text:
                    ptt_event.clear()
                    continue

                print(f"🎤 Sen: {text}", flush=True)
                reply = await agent.handle(text)
                if not isinstance(active_tts, NullTTS):
                    print(f"🤖 KhaOS: {reply}", flush=True)
                await active_tts.say(reply)

                # Discard microphone audio captured during TTS playback
                mic.drain()
                ptt_event.clear()
    finally:
        if hotkey_listener is not None:
            with contextlib.suppress(Exception):
                hotkey_listener.stop()
