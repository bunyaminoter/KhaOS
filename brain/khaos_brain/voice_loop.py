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
from khaos_brain.audio.stt import (
    CONFIRM_HOTWORDS,
    CONFIRM_PROMPT,
    SESSION_WAKE_HOTWORDS,
    WAKE_HOTWORDS,
    WhisperSTT,
)
from khaos_brain.audio.tts import NullTTS, TTSBackend, WakeAckSpeaker
from khaos_brain.audio.vad import EndpointDetector
from khaos_brain.audio.wakeword import (
    WakeWordDetector,
    is_session_close_command,
    match_wake_phrase,
)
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
            frame = await asyncio.wait_for(mic.read(), timeout=1.2)
        except TimeoutError:
            logger.warning("Mikrofon akışı 1.2 sn boyunca kare göndermedi; mikrofon yenileniyor.")
            if hasattr(mic, "areopen"):
                await mic.areopen()
            break
        detector.feed(frame)
    return detector.got_speech, detector.audio()


async def _recover_mic_if_needed(
    mic: Any,
    *,
    state: VoiceStateTracker | None = None,
) -> bool:
    """Check if microphone stream stalled or audio topology changed, and reopen seamlessly."""
    if not hasattr(mic, "needs_reopen") or not hasattr(mic, "areopen"):
        return False
    reason = mic.needs_reopen()
    if not reason:
        return False
    logger.info("Ses cihazı değişikliği / mikrofon kesintisi algılandı (%s); yeniden bağlanıyor.", reason)
    if state is not None:
        state.set_phase("idle", detail="Ses cihazı güncelleniyor...")
    ok = await mic.areopen()
    if state is not None:
        if ok:
            state.add_event("system", f"Ses cihazı güncellendi ({reason})")
            state.set_phase("idle", detail="Hey KhaOS bekleniyor")
        else:
            state.set_phase("idle", detail="Mikrofon bekleniyor...")
    return ok


async def _build_dynamic_stt_vocab(
    agent: Agent,
    settings: BrainSettings,
) -> tuple[str | None, str | None]:
    """Augment base STT prompt and hotwords with saved WhatsApp contacts and app aliases."""
    base_prompt = (settings.stt_command_prompt or "").strip() or None
    core = getattr(agent, "_core", None)
    if core is None or not hasattr(core, "call"):
        return base_prompt, None

    extra_terms: list[str] = []
    try:
        clist = await core.call("whatsapp.contacts_list", {})
        for item in (clist.get("data") or {}).get("contacts") or []:
            if isinstance(item, dict) and item.get("name"):
                extra_terms.append(str(item["name"]).strip())
    except Exception:
        pass
    try:
        alist = await core.call("apps.list", {})
        for item in (alist.get("data") or {}).get("apps") or []:
            if isinstance(item, dict) and item.get("name"):
                extra_terms.append(str(item["name"]).strip())
    except Exception:
        pass

    dedup_terms: list[str] = []
    total_chars = 0
    for term in dict.fromkeys(extra_terms):
        clean_term = term.strip()
        if not clean_term or len(dedup_terms) >= 15:
            continue
        if total_chars + len(clean_term) > 180:
            break
        dedup_terms.append(clean_term)
        total_chars += len(clean_term) + 2

    if not dedup_terms:
        return base_prompt, None

    names_str = ", ".join(dedup_terms)
    full_prompt = f"{base_prompt} Kişiler ve uygulamalar: {names_str}." if base_prompt else names_str
    return full_prompt, " ".join(dedup_terms)


async def _handle_and_speak(
    agent: Agent,
    active_tts: TTSBackend,
    text: str,
    *,
    echo_text: str | None = None,
    state: VoiceStateTracker | None = None,
    idle_detail: str = "Dinlemede",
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
                detail="Onay bekleniyor..." if has_pending else idle_detail,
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
            detail="Onay bekleniyor..." if has_pending else idle_detail,
            reply_text=reply,
            pending=pending_prompt,
        )


async def _speak_system_reply(
    active_tts: TTSBackend,
    reply: str,
    *,
    echo_user: str | None = None,
    state: VoiceStateTracker | None = None,
    idle_detail: str = "Hey KhaOS bekleniyor",
) -> None:
    """Speak a deterministic system reply (e.g. session closed) with mic echo muting."""
    if echo_user:
        print(f"🎤 Sen: {echo_user}", flush=True)
        if state is not None:
            state.add_event("user", echo_user)
    if not isinstance(active_tts, NullTTS):
        print(f"🤖 KhaOS: {reply}", flush=True)
    if state is not None:
        state.add_event("bot", reply)
        state.set_phase("speaking", detail="Yanıt seslendiriliyor...", reply_text=reply)
        state.begin_tts()
    try:
        await active_tts.say(reply)
    finally:
        if state is not None:
            state.end_tts()
            state.set_phase("idle", detail=idle_detail, reply_text=reply)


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
            silence_ms=750,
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
            if state is not None:
                state.begin_tts()
            try:
                await ack_speaker.ack()
            finally:
                if state is not None:
                    state.end_tts()
            if not isinstance(active_tts, NullTTS):
                await asyncio.sleep(0.10)

    async def _capture_command_after_ack(
        cmd_prompt_val: str | None,
        cmd_hotwords_val: str | None = None,
    ) -> str:
        """Keep mic actively listening for user's command right after saying 'Efendim?'."""
        for _ in range(2):
            mic.drain()
            print("⚡ Komut dinleniyor...", flush=True)
            if state is not None:
                state.set_phase("listening", detail="Komut dinleniyor...")
            got_cmd, cmd_audio = await _record_utterance(
                mic,
                silence_ms=settings.silence_ms,
                max_s=settings.max_record_s,
                min_speech_ms=200,
                no_speech_timeout_s=10.0,
            )
            if not got_cmd:
                return ""
            cmd_text = await _transcribe_audio(
                stt,
                cmd_audio,
                initial_prompt=cmd_prompt_val,
                hotwords=cmd_hotwords_val,
            )
            if cmd_text:
                return cmd_text
        return ""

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

    pre_roll: deque[np.ndarray] = deque(maxlen=8)
    noise_rms = 100.0
    pending_asked_at = 0.0
    last_level_ts = 0.0
    session_active = False
    cmd_prompt, cmd_hotwords = await _build_dynamic_stt_vocab(agent, settings)

    def _idle_label() -> str:
        return "Oturum açık ('KhaOS' demen yeterli)" if session_active else "Hey KhaOS bekleniyor"

    try:
        async with make_mic() as mic:
            while True:
                if ptt_event.is_set():
                    ptt_event.clear()
                    pre_roll.clear()
                    await _recover_mic_if_needed(mic, state=state)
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
                            text = await _transcribe_audio(
                                stt,
                                audio,
                                initial_prompt=cmd_prompt,
                                hotwords=cmd_hotwords,
                            )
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
                    if await _recover_mic_if_needed(mic, state=state):
                        pre_roll.clear()
                        noise_rms = 100.0
                    continue

                if await _recover_mic_if_needed(mic, state=state):
                    pre_roll.clear()
                    noise_rms = 100.0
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
                        hotwords=SESSION_WAKE_HOTWORDS if session_active else WAKE_HOTWORDS,
                    )
                if not text:
                    continue

                if awaiting_confirm:
                    await _handle_and_speak(
                        agent,
                        active_tts,
                        text,
                        state=state,
                        idle_detail=_idle_label(),
                    )
                    pending_asked_at = time.monotonic() if agent.has_pending_confirmation else 0.0
                    mic.drain()
                    ptt_event.clear()
                    continue

                active_phrases = (
                    settings.session_wake_phrases if session_active else settings.wake_phrases
                )
                matched, remainder = match_wake_phrase(text, active_phrases)
                if not matched:
                    logger.info(
                        "Wake-word eşleşmedi (oturum=%s), duyulan: %r",
                        "açık" if session_active else "kapalı",
                        text,
                    )
                    continue

                if remainder:
                    if is_session_close_command(text) or is_session_close_command(remainder):
                        session_active = False
                        logger.info("Sesli oturum kapatıldı (%r); tekrar 'Hey KhaOS' bekleniyor.", text)
                        await _speak_system_reply(
                            active_tts,
                            "Tamam, beklemedeyim.",
                            echo_user=text,
                            state=state,
                            idle_detail="Hey KhaOS bekleniyor",
                        )
                    else:
                        session_active = True
                        logger.info("Wake-word + tek nefeste komut: %r", remainder)
                        if state is not None:
                            state.add_event("wake", f"Wake-word + komut: {remainder}")
                            state.set_phase("wake", detail=settings.wake_ack_phrase)
                        await _handle_and_speak(
                            agent,
                            active_tts,
                            remainder,
                            echo_text=text,
                            state=state,
                            idle_detail=_idle_label(),
                        )
                        pending_asked_at = await _listen_for_confirmation(
                            mic, stt, agent, active_tts, state=state
                        )
                else:
                    session_active = True
                    logger.info(
                        "⚡ Uyandırma algılandı (%r, oturum=açık); '%s' denip komut dinleniyor.",
                        text,
                        settings.wake_ack_phrase,
                    )
                    print(f"⚡ Uyandırma algılandı ({settings.wake_ack_phrase})", flush=True)
                    if state is not None:
                        state.add_event("wake", f"Uyandırma algılandı ({settings.wake_ack_phrase})")
                        state.set_phase("wake", detail=settings.wake_ack_phrase)
                    await _signal_listening()
                    cmd_text = await _capture_command_after_ack(cmd_prompt, cmd_hotwords)
                    if cmd_text:
                        if is_session_close_command(cmd_text):
                            session_active = False
                            logger.info(
                                "Sesli oturum kapatıldı (%r); tekrar 'Hey KhaOS' bekleniyor.",
                                cmd_text,
                            )
                            await _speak_system_reply(
                                active_tts,
                                "Tamam, beklemedeyim.",
                                echo_user=cmd_text,
                                state=state,
                                idle_detail="Hey KhaOS bekleniyor",
                            )
                        else:
                            re_matched, stripped_cmd = match_wake_phrase(
                                cmd_text, settings.session_wake_phrases
                            )
                            effective_cmd = stripped_cmd if (re_matched and stripped_cmd) else cmd_text
                            await _handle_and_speak(
                                agent,
                                active_tts,
                                effective_cmd,
                                echo_text=cmd_text,
                                state=state,
                                idle_detail=_idle_label(),
                            )
                            pending_asked_at = await _listen_for_confirmation(
                                mic, stt, agent, active_tts, state=state
                            )
                    else:
                        logger.info("Komut algılanmadı (sessizlik), oturum açık dinlemeye dönülüyor.")
                        if state is not None:
                            state.set_phase("idle", detail=_idle_label())

                pending_asked_at = time.monotonic() if agent.has_pending_confirmation else 0.0
                mic.drain()
                ptt_event.clear()
    finally:
        if hotkey_listener is not None:
            with contextlib.suppress(Exception):
                hotkey_listener.stop()
