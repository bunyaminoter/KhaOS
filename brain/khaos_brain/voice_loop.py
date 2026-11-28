"""Voice interaction loop: continuous 'Hey KhaOS' / openWakeWord / PTT -> VAD -> STT -> Agent -> TTS."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import numpy as np

from khaos_brain.agent import Agent
from khaos_brain.audio.mic import MicStream
from khaos_brain.audio.stt import WhisperSTT
from khaos_brain.audio.tts import NullTTS, TTSBackend
from khaos_brain.audio.vad import EndpointDetector
from khaos_brain.audio.wakeword import WakeWordDetector, match_wake_phrase
from khaos_brain.config import BrainSettings

logger = logging.getLogger(__name__)


def _tone_segment(freq_hz: float, duration_s: float, sample_rate: int = 24000, amp: float = 0.30) -> np.ndarray:
    n = int(sample_rate * duration_s)
    t = np.linspace(0.0, duration_s, n, endpoint=False)
    wave = amp * np.sin(2.0 * np.pi * freq_hz * t)
    fade = min(n // 6, int(sample_rate * 0.01))
    if fade > 0:
        env = np.ones(n, dtype=np.float64)
        env[:fade] = np.linspace(0.0, 1.0, fade)
        env[-fade:] = np.linspace(1.0, 0.0, fade)
        wave = wave * env
    return wave.astype(np.float32)


def _play_beep_sync() -> None:
    try:
        import sounddevice as sd

        sample_rate = 24000
        gap = np.zeros(int(sample_rate * 0.025), dtype=np.float32)
        chime = np.concatenate(
            [
                _tone_segment(880.0, 0.09, sample_rate, amp=0.30),
                gap,
                _tone_segment(1174.66, 0.13, sample_rate, amp=0.30),
            ]
        )
        sd.play(chime, sample_rate)
        sd.wait()
    except Exception as exc:
        logger.warning("Bip sesi çalınamadı: %s", exc)


async def _record_utterance(
    mic: Any,
    *,
    silence_ms: int,
    max_s: float,
    min_speech_ms: int = 300,
    seed_frames: list[np.ndarray] | None = None,
) -> tuple[bool, np.ndarray]:
    detector = EndpointDetector(
        silence_ms=silence_ms,
        max_s=max_s,
        min_speech_ms=min_speech_ms,
    )
    if seed_frames:
        for frame in seed_frames:
            if detector.feed(frame):
                return detector.got_speech, detector.audio()

    while not detector.finished:
        frame = await mic.read()
        detector.feed(frame)
    return detector.got_speech, detector.audio()


async def _handle_and_speak(
    agent: Agent,
    active_tts: TTSBackend,
    text: str,
    *,
    echo_text: str | None = None,
) -> None:
    print(f"🎤 Sen: {echo_text or text}", flush=True)
    reply = await agent.handle(text)
    if not isinstance(active_tts, NullTTS):
        print(f"🤖 KhaOS: {reply}", flush=True)
    await active_tts.say(reply)


async def run_voice(
    agent: Agent,
    settings: BrainSettings,
    *,
    use_wake: bool = True,
    use_ptt: bool = True,
    tts: TTSBackend | None = None,
    beep_fn: Callable[[], None] | None = None,
    mic_factory: Callable[[], Any] | None = None,
    stt_override: Any = None,
) -> None:
    """Run the continuous voice assistant loop until cancelled/interrupted."""
    active_tts: TTSBackend = tts or NullTTS()
    play_beep = beep_fn or _play_beep_sync
    make_mic = mic_factory or (lambda: MicStream(device=settings.mic_device))

    if stt_override is not None:
        stt = stt_override
    else:
        stt = WhisperSTT(settings)
        print("Whisper modeli hazırlanıyor...", flush=True)
        await asyncio.to_thread(stt.warmup)
        print(f"STT hazır (cihaz={stt.active_device}).", flush=True)

    wake_detector: WakeWordDetector | None = None
    use_whisper_wake = use_wake and settings.wake_mode == "whisper"

    if use_wake and settings.wake_mode == "openwakeword":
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
    if use_whisper_wake:
        triggers.append('wake-word ("Hey KhaOS")')
    elif wake_detector is not None:
        triggers.append(f"wake-word ({settings.wake_word_model})")
    if hotkey_listener is not None:
        triggers.append(f"PTT ({settings.ptt_hotkey})")
    if not triggers and stt_override is None:
        raise RuntimeError(
            "Ne wake-word ne de push-to-talk başlatılabildi. --text modunu kullanabilirsiniz."
        )
    print(f"KhaOS Brain dinlemede [{', '.join(triggers)}]. Çıkış için Ctrl+C.", flush=True)

    pre_roll: deque[np.ndarray] = deque(maxlen=6)
    noise_rms = 100.0
    pending_asked_at = 0.0

    try:
        async with make_mic() as mic:
            while True:
                if ptt_event.is_set():
                    ptt_event.clear()
                    pre_roll.clear()
                    await asyncio.to_thread(play_beep)
                    mic.drain()
                    got_speech, audio = await _record_utterance(
                        mic,
                        silence_ms=settings.silence_ms,
                        max_s=settings.max_record_s,
                    )
                    if got_speech:
                        text = await stt.transcribe(audio)
                        if text:
                            await _handle_and_speak(agent, active_tts, text)
                            pending_asked_at = (
                                time.monotonic() if agent.has_pending_confirmation else 0.0
                            )
                    mic.drain()
                    ptt_event.clear()
                    continue

                try:
                    frame = await asyncio.wait_for(mic.read(), timeout=0.1)
                except TimeoutError:
                    continue

                if wake_detector is not None:
                    if wake_detector.process(frame):
                        logger.info("Wake-word (openWakeWord) algılandı, komut bekleniyor.")
                        await asyncio.to_thread(play_beep)
                        mic.drain()
                        got_speech, audio = await _record_utterance(
                            mic,
                            silence_ms=settings.silence_ms,
                            max_s=settings.max_record_s,
                        )
                        if got_speech:
                            text = await stt.transcribe(audio)
                            if text:
                                await _handle_and_speak(agent, active_tts, text)
                                pending_asked_at = (
                                    time.monotonic() if agent.has_pending_confirmation else 0.0
                                )
                        mic.drain()
                        ptt_event.clear()
                    continue

                if not use_whisper_wake:
                    continue

                rms = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2))) if frame.size else 0.0
                threshold = max(noise_rms * 3.0, 350.0)
                if rms < threshold:
                    pre_roll.append(frame)
                    noise_rms = 0.95 * noise_rms + 0.05 * min(rms, 800.0)
                    continue

                seed = [*pre_roll, frame]
                pre_roll.clear()
                got_speech, audio = await _record_utterance(
                    mic,
                    silence_ms=settings.wake_silence_ms,
                    max_s=settings.max_record_s,
                    min_speech_ms=240,
                    seed_frames=seed,
                )
                if not got_speech:
                    continue

                text = await stt.transcribe(audio, initial_prompt="Hey KhaOS, Hey Kaos, Hey Keos.")
                if not text:
                    continue

                if agent.has_pending_confirmation and (time.monotonic() - pending_asked_at) < 15.0:
                    await _handle_and_speak(agent, active_tts, text)
                    pending_asked_at = time.monotonic() if agent.has_pending_confirmation else 0.0
                    mic.drain()
                    ptt_event.clear()
                    continue

                matched, remainder = match_wake_phrase(text, settings.wake_phrases)
                if not matched:
                    logger.info("Wake-word eşleşmedi, duyulan: %r", text)
                    continue

                if remainder:
                    logger.info("Wake-word + tek nefeste komut: %r", remainder)
                    await _handle_and_speak(agent, active_tts, remainder, echo_text=text)
                else:
                    logger.info("⚡ Uyandırma algılandı (%r); bip çalınıp komut dinleniyor.", text)
                    print("⚡ Uyandırma algılandı, komutunuzu söyleyin...", flush=True)
                    await asyncio.to_thread(play_beep)
                    mic.drain()
                    got_cmd, cmd_audio = await _record_utterance(
                        mic,
                        silence_ms=settings.silence_ms,
                        max_s=settings.max_record_s,
                    )
                    if got_cmd:
                        cmd_text = await stt.transcribe(cmd_audio)
                        if cmd_text:
                            await _handle_and_speak(agent, active_tts, cmd_text)

                pending_asked_at = time.monotonic() if agent.has_pending_confirmation else 0.0
                mic.drain()
                ptt_event.clear()
    finally:
        if hotkey_listener is not None:
            with contextlib.suppress(Exception):
                hotkey_listener.stop()
