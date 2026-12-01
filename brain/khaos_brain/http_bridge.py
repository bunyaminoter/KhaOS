"""Lightweight aiohttp HTTP bridge allowing KhaOS Pulse to ask KhaOS Brain remotely."""

from __future__ import annotations

import asyncio
import inspect
import io
import logging
import secrets
import wave
from typing import Any

import numpy as np
from aiohttp import web

from khaos_brain import __version__
from khaos_brain.audio.stt import CONFIRM_HOTWORDS, CONFIRM_PROMPT
from khaos_brain.state import VoiceStateTracker

logger = logging.getLogger(__name__)


def _is_error_reply(reply: str) -> bool:
    return reply.startswith("İşlem başarısız oldu:") or reply.startswith("Yapay zekâ yanıt veremedi:")


def decode_audio_to_16k_int16(raw: bytes, fallback_sr: int = 16000) -> np.ndarray:
    """Decode WAV or raw 16-bit LE PCM bytes into 16kHz mono int16 ndarray."""
    if not raw:
        return np.zeros(0, dtype=np.int16)

    sample_rate = fallback_sr
    channels = 1

    if raw[:4] == b"RIFF":
        with wave.open(io.BytesIO(raw), "rb") as wf:
            sample_rate = int(wf.getframerate())
            channels = int(wf.getnchannels())
            sampwidth = int(wf.getsampwidth())
            if sampwidth != 2:
                raise ValueError(f"Desteklenmeyen WAV örnek genişliği: {sampwidth * 8} bit")
            pcm_bytes = wf.readframes(wf.getnframes())
    else:
        pcm_bytes = raw

    even_len = len(pcm_bytes) - (len(pcm_bytes) % 2)
    if even_len <= 0:
        return np.zeros(0, dtype=np.int16)

    samples = np.frombuffer(pcm_bytes[:even_len], dtype=np.int16)
    if channels > 1:
        usable = len(samples) - (len(samples) % channels)
        if usable <= 0:
            return np.zeros(0, dtype=np.int16)
        samples = samples[:usable].reshape(-1, channels).mean(axis=1).astype(np.int16)

    if sample_rate <= 0:
        sample_rate = 16000

    if sample_rate != 16000 and samples.size > 1:
        target_len = max(1, int(round(samples.size * (16000.0 / sample_rate))))
        src_x = np.linspace(0.0, 1.0, samples.size, endpoint=False)
        dst_x = np.linspace(0.0, 1.0, target_len, endpoint=False)
        resampled = np.interp(dst_x, src_x, samples.astype(np.float32))
        f32 = resampled
    else:
        f32 = samples.astype(np.float32)

    if f32.size > 0:
        f32 = f32 - float(np.mean(f32))
        peak = float(np.max(np.abs(f32)))
        if 120.0 < peak < 20000.0:
            gain = min(8.0, 22000.0 / peak)
            f32 = f32 * gain
        samples = np.clip(np.round(f32), -32768, 32767).astype(np.int16)

    return np.ascontiguousarray(samples, dtype=np.int16)


class BrainHttpBridge:
    """Exposes /health, /status, POST /ask, and POST /ask_audio for remote/UI clients."""

    def __init__(
        self,
        agent: Any,
        token: str,
        *,
        host: str = "0.0.0.0",
        port: int = 8767,
        state: VoiceStateTracker | None = None,
        stt: Any = None,
        tts: Any = None,
        stt_prompt: str | None = None,
    ) -> None:
        self._agent = agent
        self._token = token
        self._host = host
        self._port = port
        self._state = state
        self._stt = stt
        self._tts = tts
        self._stt_prompt = stt_prompt
        self._lock = asyncio.Lock()
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self.bound_port: int | None = None

    def _build_app(self) -> web.Application:
        app = web.Application(client_max_size=10 * 1024 * 1024)
        app.router.add_get("/health", self._handle_health)
        app.router.add_get("/status", self._handle_status)
        app.router.add_post("/ask", self._handle_ask)
        app.router.add_post("/ask_audio", self._handle_ask_audio)
        return app

    async def _handle_health(self, request: web.Request) -> web.Response:
        return web.json_response({"status": "ok", "version": __version__})

    async def _handle_status(self, request: web.Request) -> web.Response:
        provided = request.headers.get("X-KhaOS-Token") or ""
        if not provided or not secrets.compare_digest(provided, self._token):
            return web.json_response(
                {"ok": False, "error": "Invalid or missing X-KhaOS-Token"},
                status=401,
            )
        snap = (
            self._state.snapshot()
            if self._state is not None
            else {"phase": "idle", "audio_level": 0.0, "events": [], "errors": []}
        )
        return web.json_response({"status": "ok", "version": __version__, **snap})

    async def _handle_ask(self, request: web.Request) -> web.Response:
        provided = request.headers.get("X-KhaOS-Token") or ""
        if not provided or not secrets.compare_digest(provided, self._token):
            return web.json_response(
                {"ok": False, "error": "Invalid or missing X-KhaOS-Token"},
                status=401,
            )

        try:
            payload = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "Invalid JSON body"}, status=400)

        text = payload.get("text") if isinstance(payload, dict) else None
        if not isinstance(text, str) or not text.strip():
            return web.json_response(
                {"ok": False, "error": "Field 'text' must be a non-empty string"},
                status=400,
            )

        cleaned = text.strip()
        async with self._lock:
            if self._state is not None:
                self._state.add_event("user", cleaned)
                self._state.set_phase("thinking", detail="Komut işleniyor...", user_text=cleaned)
            reply = await self._agent.handle(cleaned)
            if self._state is not None:
                if _is_error_reply(reply):
                    self._state.record_error("agent", reply)
                else:
                    self._state.add_event("bot", reply)
                pending_prompt = getattr(self._agent, "pending_prompt", None)
                has_pending = bool(getattr(self._agent, "has_pending_confirmation", False))
                self._state.set_phase(
                    "confirming" if has_pending else "idle",
                    detail="Onay bekleniyor..." if has_pending else "Dinlemede",
                    reply_text=reply,
                    pending=pending_prompt,
                )
        needs_conf = bool(getattr(self._agent, "has_pending_confirmation", False))
        return web.json_response({"ok": True, "reply": reply, "needs_confirmation": needs_conf})

    async def _handle_ask_audio(self, request: web.Request) -> web.Response:
        provided = request.headers.get("X-KhaOS-Token") or ""
        if not provided or not secrets.compare_digest(provided, self._token):
            return web.json_response(
                {"ok": False, "error": "Invalid or missing X-KhaOS-Token"},
                status=401,
            )
        if self._stt is None:
            return web.json_response(
                {"ok": False, "error": "STT motoru aktif değil"},
                status=503,
            )

        raw = await request.read()
        if not raw:
            return web.json_response(
                {"ok": False, "error": "Boş ses verisi"},
                status=400,
            )

        try:
            sample_rate = int(request.query.get("sample_rate") or 16000)
        except ValueError:
            sample_rate = 16000
        source = (request.query.get("source") or "watch").strip() or "watch"
        speak = request.query.get("speak") != "0"

        try:
            audio = decode_audio_to_16k_int16(raw, fallback_sr=sample_rate)
        except Exception as exc:
            return web.json_response(
                {"ok": False, "error": f"Geçersiz ses formatı: {exc}"},
                status=400,
            )

        if audio.size == 0:
            return web.json_response(
                {"ok": False, "error": "Ses verisi çözümlenemedi"},
                status=400,
            )

        async with self._lock:
            if self._state is not None:
                msg = (
                    "Saat mikrofonundan ses alındı"
                    if source == "watch"
                    else "Telefon mikrofonundan ses alındı (saat HFP bağlı değil)"
                )
                self._state.add_event("wake", msg)
                self._state.set_phase("listening", detail="Saat sesi çözülüyor...")

            awaiting_confirm = bool(getattr(self._agent, "has_pending_confirmation", False))
            stt_params = inspect.signature(self._stt.transcribe).parameters
            transcribe_kwargs: dict[str, Any] = {
                "initial_prompt": CONFIRM_PROMPT if awaiting_confirm else self._stt_prompt
            }
            if "vad_filter" in stt_params:
                transcribe_kwargs["vad_filter"] = False
            if awaiting_confirm and "hotwords" in stt_params:
                transcribe_kwargs["hotwords"] = CONFIRM_HOTWORDS
            transcript = (
                await self._stt.transcribe(audio, **transcribe_kwargs)
            ).strip()
            if not transcript:
                if self._state is not None:
                    self._state.set_phase("idle", detail="Dinlemede")
                return web.json_response(
                    {
                        "ok": True,
                        "transcript": "",
                        "reply": "Ses algılanamadı, tekrar söyler misin?",
                    }
                )

            print(f"🎤 Sen ({source}): {transcript}", flush=True)
            if self._state is not None:
                self._state.add_event("user", transcript)
                self._state.set_phase("thinking", detail="Komut işleniyor...", user_text=transcript)

            reply = await self._agent.handle(transcript)
            print(f"🤖 KhaOS: {reply}", flush=True)

            if self._state is not None:
                if _is_error_reply(reply):
                    self._state.record_error("agent", reply)
                else:
                    self._state.add_event("bot", reply)
                if speak and reply and self._tts is not None:
                    pending_prompt = getattr(self._agent, "pending_prompt", None)
                    self._state.set_phase(
                        "speaking",
                        detail="Yanıt seslendiriliyor...",
                        reply_text=reply,
                        pending=pending_prompt,
                    )

            if speak and reply and self._tts is not None:
                if self._state is not None:
                    self._state.begin_tts()
                try:
                    await self._tts.say(reply)
                finally:
                    if self._state is not None:
                        self._state.end_tts()

            if self._state is not None:
                pending_prompt = getattr(self._agent, "pending_prompt", None)
                has_pending = bool(getattr(self._agent, "has_pending_confirmation", False))
                self._state.set_phase(
                    "confirming" if has_pending else "idle",
                    detail="Onay bekleniyor..." if has_pending else "Dinlemede",
                    reply_text=reply,
                    pending=pending_prompt,
                )

        needs_conf = bool(getattr(self._agent, "has_pending_confirmation", False))
        return web.json_response(
            {
                "ok": True,
                "transcript": transcript,
                "reply": reply,
                "needs_confirmation": needs_conf,
            }
        )

    async def start(self) -> bool:
        """Start the HTTP bridge server; return False (without crashing Brain) on bind failure."""
        if self._runner is not None:
            return True

        runner = web.AppRunner(self._build_app(), access_log=None)
        await runner.setup()
        last_exc: OSError | None = None
        max_attempts = 4 if self._port != 0 else 1
        site: web.TCPSite | None = None
        for attempt in range(max_attempts):
            site = web.TCPSite(runner, host=self._host, port=self._port, reuse_address=True)
            try:
                await site.start()
                last_exc = None
                break
            except OSError as exc:
                last_exc = exc
                if attempt + 1 < max_attempts:
                    await asyncio.sleep(0.35)
        if last_exc is not None or site is None:
            logger.warning(
                "BrainHttpBridge %s:%d başlatılamadı (%s); sesli mod köprüsüz devam edecek.",
                self._host,
                self._port,
                last_exc,
            )
            await runner.cleanup()
            return False

        self._runner = runner
        self._site = site
        server = getattr(site, "_server", None)
        sockets = getattr(server, "sockets", None)
        if sockets:
            self.bound_port = int(sockets[0].getsockname()[1])
        else:
            self.bound_port = self._port
        logger.info("BrainHttpBridge listening on http://%s:%d", self._host, self.bound_port)
        return True

    async def stop(self) -> None:
        """Stop the HTTP bridge server cleanly."""
        if self._runner is not None:
            try:
                await self._runner.cleanup()
            finally:
                self._runner = None
                self._site = None
                self.bound_port = None
