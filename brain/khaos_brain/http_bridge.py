"""Lightweight aiohttp HTTP bridge allowing KhaOS Pulse to ask KhaOS Brain remotely."""

from __future__ import annotations

import asyncio
import logging
import secrets
from typing import Any

from aiohttp import web

from khaos_brain import __version__
from khaos_brain.state import VoiceStateTracker

logger = logging.getLogger(__name__)


def _is_error_reply(reply: str) -> bool:
    return reply.startswith("İşlem başarısız oldu:") or reply.startswith("Yapay zekâ yanıt veremedi:")


class BrainHttpBridge:
    """Exposes /health, /status, and token-authenticated POST /ask for remote/UI clients."""

    def __init__(
        self,
        agent: Any,
        token: str,
        *,
        host: str = "0.0.0.0",
        port: int = 8767,
        state: VoiceStateTracker | None = None,
    ) -> None:
        self._agent = agent
        self._token = token
        self._host = host
        self._port = port
        self._state = state
        self._lock = asyncio.Lock()
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self.bound_port: int | None = None

    def _build_app(self) -> web.Application:
        app = web.Application()
        app.router.add_get("/health", self._handle_health)
        app.router.add_get("/status", self._handle_status)
        app.router.add_post("/ask", self._handle_ask)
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
        return web.json_response({"ok": True, "reply": reply})

    async def start(self) -> bool:
        """Start the HTTP bridge server; return False (without crashing Brain) on bind failure."""
        if self._runner is not None:
            return True

        runner = web.AppRunner(self._build_app(), access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, host=self._host, port=self._port)
        try:
            await site.start()
        except OSError as exc:
            logger.warning(
                "BrainHttpBridge %s:%d başlatılamadı (%s); sesli mod köprüsüz devam edecek.",
                self._host,
                self._port,
                exc,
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
