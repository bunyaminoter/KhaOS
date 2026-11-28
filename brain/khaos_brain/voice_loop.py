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
from khaos_brain.audio.tts import NullTTS, TTSBackend, WakeAckSpeaker
from khaos_brain.audio.vad import EndpointDetector
from khaos_brain.audio.wakeword import WakeWordDetector, match_wake_phrase
from khaos_brain.config import BrainSettings

logger = logging.getLogger(__name__)


async def _record_utterance(
    mic: Any,
    *,
    silence_ms: int,
    max_s: float,
    min_speech_ms: int = 300,
    no_speech_timeout_s: float = 5.0,
    seed_frames: list[np.ndarray] | None = None,
) -> tuple[bool, np.ndarray]:
    detector = EndpointDetector(
        silence_ms=silence_ms,
        max_s=max_s,
        min_speech_ms=min_speech_ms,
        no_speech_timeout_s=no_speech_timeout_s,
    )
    if seed_frames:
        for frame in seed_frames:
            if detector.feed(frame):
                return detector.got_speech, detector.audio()

    while not detector.finished:
        try:
            frame = await asyncio.wait_for(mic.read(), timeout=3.0)
        except TimeoutError:
            logger.warning("Mikrofon akışı 3 sn boyunca kare göndermedi; kayıt sonlandırılıyor.")
            break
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
    make_mic = mic_factory or (lambda: MicStream(device=settings.mic_device))

    ack_speaker = WakeAckSpeaker(active_tts, settings.wake_ack_phrase)
    await ack_speaker.prepare()

    async def _signal_listening() -> None:
        if beep_fn is not None:
            await asyncio.to_thread(beep_fn)
        else:
            await ack_speaker.ack()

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
    cmd_prompt = settings.stt_command_prompt or None
    wake_prompt = f"Hey KhaOS. {settings.stt_command_prompt}".strip()

    try:
        async with make_mic() as mic:
            while True:
                if ptt_event.is_set():
                    ptt_event.clear()
                    pre_roll.clear()
                    await _signal_listening()
                    mic.drain()
                    got_speech, audio = await _record_utterance(
                        mic,
                        silence_ms=settings.silence_ms,
                        max_s=settings.max_record_s,
                    )
                    if got_speech:
                        text = await stt.transcribe(audio, initial_prompt=cmd_prompt)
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
                        await _signal_listening()
                        mic.drain()
                        got_speech, audio = await _record_utterance(
                            mic,
                            silence_ms=settings.silence_ms,
                            max_s=settings.max_record_s,
                        )
                        if got_speech:
                            text = await stt.transcribe(audio, initial_prompt=cmd_prompt)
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
                threshold = min(max(noise_rms * 2.2, 260.0), 700.0)
                if rms < threshold:
                    pre_roll.append(frame)
                    noise_rms = 0.95 * noise_rms + 0.05 * min(rms, 250.0)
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

                text = await stt.transcribe(audio, initial_prompt=wake_prompt)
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
                    logger.info("⚡ Uyandırma algılandı (%r); '%s' denip komut dinleniyor.", text, settings.wake_ack_phrase)
                    print(f"⚡ Uyandırma algılandı ({settings.wake_ack_phrase})", flush=True)
                    await _signal_listening()
                    mic.drain()
                    print("⚡ Komut dinleniyor...", flush=True)
                    got_cmd, cmd_audio = await _record_utterance(
                        mic,
                        silence_ms=settings.silence_ms,
                        max_s=settings.max_record_s,
                        min_speech_ms=200,
                        no_speech_timeout_s=6.0,
                    )
                    if got_cmd:
                        cmd_text = await stt.transcribe(cmd_audio, initial_prompt=cmd_prompt)
                        if cmd_text:
                            await _handle_and_speak(agent, active_tts, cmd_text)
                        else:
                            logger.info("Komut algılanmadı (boş transkript), dinlemeye dönülüyor.")
                    else:
                        logger.info("Komut algılanmadı (sessizlik), dinlemeye dönülüyor.")

                pending_asked_at = time.monotonic() if agent.has_pending_confirmation else 0.0
                mic.drain()
                ptt_event.clear()
    finally:
        if hotkey_listener is not None:
            with contextlib.suppress(Exception):
                hotkey_listener.stop()
