"""Voice interaction loop: continuous 'Hey KhaOS' / openWakeWord / PTT -> VAD -> STT -> Agent -> TTS."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import time
from collections import deque
from collections.abc import Callable
from typing import Any

import numpy as np

from khaos_brain.agent import Agent
from khaos_brain.audio.mic import MicStream
from khaos_brain.audio.stt import CONFIRM_HOTWORDS, CONFIRM_PROMPT, WAKE_HOTWORDS, WhisperSTT
from khaos_brain.audio.tts import NullTTS, TTSBackend, WakeAckSpeaker
from khaos_brain.audio.vad import EndpointDetector
from khaos_brain.audio.wakeword import WakeWordDetector, match_wake_phrase
from khaos_brain.config import BrainSettings
from khaos_brain.state import VoiceStateTracker

logger = logging.getLogger(__name__)


async def _transcribe_audio(
    stt: Any,
    audio: np.ndarray,
    *,
    initial_prompt: str | None = None,
    hotwords: str | None = None,
) -> str:
    kwargs: dict[str, Any] = {"initial_prompt": initial_prompt}
    if hotwords and "hotwords" in inspect.signature(stt.transcribe).parameters:
        kwargs["hotwords"] = hotwords
    return await stt.transcribe(audio, **kwargs)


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
    state: VoiceStateTracker | None = None,
) -> None:
    spoken_user = echo_text or text
    print(f"🎤 Sen: {spoken_user}", flush=True)
    if state is not None:
        state.add_event("user", spoken_user)
        state.set_phase("thinking", detail="Komut işleniyor...", user_text=spoken_user)
    reply = await agent.handle(text)
    if not reply:
        if state is not None:
            pending_prompt = getattr(agent, "pending_prompt", None)
            has_pending = bool(agent.has_pending_confirmation)
            state.set_phase(
                "confirming" if has_pending else "idle",
                detail="Onay bekleniyor..." if has_pending else "Dinlemede",
                pending=pending_prompt,
            )
        return
    if not isinstance(active_tts, NullTTS):
        print(f"🤖 KhaOS: {reply}", flush=True)
    if state is not None:
        if reply.startswith("İşlem başarısız oldu:") or reply.startswith("Yapay zekâ yanıt veremedi:"):
            state.record_error("agent", reply)
        else:
            state.add_event("bot", reply)
        pending_prompt = getattr(agent, "pending_prompt", None)
        state.set_phase(
            "speaking",
            detail="Yanıt seslendiriliyor...",
            reply_text=reply,
            pending=pending_prompt,
        )
    if state is not None:
        state.begin_tts()
    try:
        await active_tts.say(reply)
    finally:
        if state is not None:
            state.end_tts()
    if state is not None:
        pending_prompt = getattr(agent, "pending_prompt", None)
        has_pending = bool(agent.has_pending_confirmation)
        state.set_phase(
            "confirming" if has_pending else "idle",
            detail="Onay bekleniyor..." if has_pending else "Dinlemede",
            reply_text=reply,
            pending=pending_prompt,
        )


async def _listen_for_confirmation(
    mic: Any,
    stt: Any,
    agent: Agent,
    active_tts: TTSBackend,
    *,
    state: VoiceStateTracker | None = None,
) -> float:
    """Keep PC mic actively listening right after a confirmation prompt is spoken."""
    attempts = 0
    while agent.has_pending_confirmation and attempts < 2:
        attempts += 1
        if not isinstance(active_tts, NullTTS):
            await asyncio.sleep(0.2)
        mic.drain()
        print("⚡ Onay bekleniyor (Evet / Hayır)...", flush=True)
        if state is not None:
            state.set_phase(
                "confirming",
                detail="Onay bekleniyor (Evet / Hayır)...",
                pending=getattr(agent, "pending_prompt", None),
            )
        got_confirm, confirm_audio = await _record_utterance(
            mic,
            silence_ms=650,
            max_s=6.0,
            min_speech_ms=150,
            no_speech_timeout_s=8.0,
        )
        if not got_confirm:
            break
        confirm_text = await _transcribe_audio(
            stt,
            confirm_audio,
            initial_prompt=CONFIRM_PROMPT,
            hotwords=CONFIRM_HOTWORDS,
        )
        if not confirm_text:
            continue
        await _handle_and_speak(agent, active_tts, confirm_text, state=state)
        if not agent.has_pending_confirmation:
            break
    return time.monotonic() if agent.has_pending_confirmation else 0.0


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
    state: VoiceStateTracker | None = None,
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
        if state is not None:
            state.stt_device = getattr(stt, "active_device", None) or "override"
    else:
        stt = WhisperSTT(settings)
        print("Whisper modeli hazırlanıyor...", flush=True)
        await asyncio.to_thread(stt.warmup)
        print(f"STT hazır (cihaz={stt.active_device}).", flush=True)
        if state is not None:
            state.stt_device = stt.active_device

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
    if state is not None:
        state.set_phase("idle", detail="Hey KhaOS bekleniyor")
        state.add_event("system", f"KhaOS Brain dinlemede [{', '.join(triggers)}]")

    pre_roll: deque[np.ndarray] = deque(maxlen=6)
    noise_rms = 100.0
    pending_asked_at = 0.0
    last_level_ts = 0.0
    cmd_prompt = settings.stt_command_prompt or None

    try:
        async with make_mic() as mic:
            while True:
                if ptt_event.is_set():
                    ptt_event.clear()
                    pre_roll.clear()
                    if state is not None:
                        state.set_phase("wake", detail=settings.wake_ack_phrase)
                    await _signal_listening()
                    mic.drain()
                    if state is not None:
                        state.set_phase("listening", detail="Komut dinleniyor...")
                    got_speech, audio = await _record_utterance(
                        mic,
                        silence_ms=settings.silence_ms,
                        max_s=settings.max_record_s,
                    )
                    if got_speech:
                        if agent.has_pending_confirmation:
                            text = await _transcribe_audio(
                                stt,
                                audio,
                                initial_prompt=CONFIRM_PROMPT,
                                hotwords=CONFIRM_HOTWORDS,
                            )
                        else:
                            text = await _transcribe_audio(stt, audio, initial_prompt=cmd_prompt)
                        if text:
                            await _handle_and_speak(agent, active_tts, text, state=state)
                            pending_asked_at = await _listen_for_confirmation(
                                mic, stt, agent, active_tts, state=state
                            )
                        elif state is not None:
                            state.set_phase("idle", detail="Dinlemede")
                    elif state is not None:
                        state.set_phase("idle", detail="Dinlemede")
                    mic.drain()
                    ptt_event.clear()
                    continue

                try:
                    frame = await asyncio.wait_for(mic.read(), timeout=0.1)
                except TimeoutError:
                    continue

                if state is not None and state.is_tts_muted(1.2):
                    pre_roll.clear()
                    mic.drain()
                    continue

                if wake_detector is not None:
                    if wake_detector.process(frame):
                        logger.info("Wake-word (openWakeWord) algılandı, komut bekleniyor.")
                        if state is not None:
                            state.add_event("wake", f"Uyandırma algılandı ({settings.wake_ack_phrase})")
                            state.set_phase("wake", detail=settings.wake_ack_phrase)
                        await _signal_listening()
                        mic.drain()
                        if state is not None:
                            state.set_phase("listening", detail="Komut dinleniyor...")
                        got_speech, audio = await _record_utterance(
                            mic,
                            silence_ms=settings.silence_ms,
                            max_s=settings.max_record_s,
                        )
                        if got_speech:
                            if agent.has_pending_confirmation:
                                text = await _transcribe_audio(
                                    stt,
                                    audio,
                                    initial_prompt=CONFIRM_PROMPT,
                                    hotwords=CONFIRM_HOTWORDS,
                                )
                            else:
                                text = await _transcribe_audio(stt, audio, initial_prompt=cmd_prompt)
                            if text:
                                await _handle_and_speak(agent, active_tts, text, state=state)
                                pending_asked_at = await _listen_for_confirmation(
                                    mic, stt, agent, active_tts, state=state
                                )
                            elif state is not None:
                                state.set_phase("idle", detail="Dinlemede")
                        elif state is not None:
                            state.set_phase("idle", detail="Dinlemede")
                        mic.drain()
                        ptt_event.clear()
                    continue

                if not use_whisper_wake:
                    continue

                rms = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2))) if frame.size else 0.0
                if state is not None:
                    now = time.monotonic()
                    if (now - last_level_ts) >= 0.06:
                        last_level_ts = now
                        state.set_audio_level(min(1.0, rms / 2200.0))
                threshold = min(max(noise_rms * 2.5, 300.0), 750.0)
                if rms < threshold:
                    pre_roll.append(frame)
                    noise_rms = 0.95 * noise_rms + 0.05 * min(rms, 300.0)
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

                effective_pending_ts = max(
                    pending_asked_at,
                    float(getattr(agent, "pending_created_at", 0.0) or 0.0),
                )
                awaiting_confirm = (
                    agent.has_pending_confirmation
                    and (time.monotonic() - effective_pending_ts) < 20.0
                )
                if awaiting_confirm:
                    text = await _transcribe_audio(
                        stt,
                        audio,
                        initial_prompt=CONFIRM_PROMPT,
                        hotwords=CONFIRM_HOTWORDS,
                    )
                else:
                    text = await _transcribe_audio(
                        stt,
                        audio,
                        initial_prompt=None,
                        hotwords=WAKE_HOTWORDS,
                    )
                if not text:
                    continue

                if awaiting_confirm:
                    await _handle_and_speak(agent, active_tts, text, state=state)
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
                    if state is not None:
                        state.add_event("wake", f"Wake-word + komut: {remainder}")
                        state.set_phase("wake", detail=settings.wake_ack_phrase)
                    await _handle_and_speak(agent, active_tts, remainder, echo_text=text, state=state)
                    pending_asked_at = await _listen_for_confirmation(
                        mic, stt, agent, active_tts, state=state
                    )
                else:
                    logger.info("⚡ Uyandırma algılandı (%r); '%s' denip komut dinleniyor.", text, settings.wake_ack_phrase)
                    print(f"⚡ Uyandırma algılandı ({settings.wake_ack_phrase})", flush=True)
                    if state is not None:
                        state.add_event("wake", f"Uyandırma algılandı ({settings.wake_ack_phrase})")
                        state.set_phase("wake", detail=settings.wake_ack_phrase)
                    await _signal_listening()
                    mic.drain()
                    print("⚡ Komut dinleniyor...", flush=True)
                    if state is not None:
                        state.set_phase("listening", detail="Komut dinleniyor...")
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
                            await _handle_and_speak(agent, active_tts, cmd_text, state=state)
                            pending_asked_at = await _listen_for_confirmation(
                                mic, stt, agent, active_tts, state=state
                            )
                        else:
                            logger.info("Komut algılanmadı (boş transkript), dinlemeye dönülüyor.")
                            if state is not None:
                                state.set_phase("idle", detail="Dinlemede")
                    else:
                        logger.info("Komut algılanmadı (sessizlik), dinlemeye dönülüyor.")
                        if state is not None:
                            state.set_phase("idle", detail="Dinlemede")

                pending_asked_at = time.monotonic() if agent.has_pending_confirmation else 0.0
                mic.drain()
                ptt_event.clear()
    finally:
        if hotkey_listener is not None:
            with contextlib.suppress(Exception):
                hotkey_listener.stop()
