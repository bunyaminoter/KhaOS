"""WebSocket client for communicating with KhaOS Core."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import Any

import websockets
from websockets.asyncio.client import ClientConnection

from khaos_brain import __version__

logger = logging.getLogger(__name__)


class CoreClientError(RuntimeError):
    """Base error for KhaOS Core client communication."""


class CoreAuthError(CoreClientError):
    """Raised when KhaOS Core rejects authentication."""


class CoreClient:
    """Async WebSocket client speaking the KhaOS Core v0.1.0 protocol."""

    def __init__(self, url: str, token: str, *, request_timeout_s: float = 25.0) -> None:
        self._url = url
        self._token = token
        self._request_timeout_s = request_timeout_s
        self._ws: ClientConnection | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._pending_results: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._pending_actions: asyncio.Future[list[dict[str, Any]]] | None = None
        self._counter = 0
        self.session: str | None = None
        self.udp_port: int | None = None

    async def __aenter__(self) -> CoreClient:
        await self.connect()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.close()

    async def connect(self) -> None:
        """Open WebSocket connection, perform hello/welcome handshake, and start reader."""
        if self._ws is not None:
            return

        ws = await websockets.connect(self._url, max_size=16 * 1024 * 1024)
        try:
            hello = {
                "type": "hello",
                "token": self._token,
                "client": "brain",
                "version": __version__,
            }
            await ws.send(json.dumps(hello))
            raw = await asyncio.wait_for(ws.recv(), timeout=self._request_timeout_s)
            data = json.loads(raw)
        except websockets.exceptions.ConnectionClosed as exc:
            await ws.close()
            if exc.code == 4401:
                raise CoreAuthError("Authentication rejected by KhaOS Core (4401)") from exc
            raise CoreClientError(f"Connection closed during handshake: {exc}") from exc
        except Exception as exc:
            await ws.close()
            raise CoreClientError(f"Handshake failed: {exc}") from exc

        if data.get("type") == "error":
            code = data.get("code", "auth_failed")
            msg = data.get("message", "Authentication failed")
            await ws.close()
            if code in {"auth_failed", "not_authenticated"}:
                raise CoreAuthError(msg)
            raise CoreClientError(f"{code}: {msg}")

        if data.get("type") != "welcome":
            await ws.close()
            raise CoreClientError(f"Unexpected handshake response: {data}")

        self.session = data.get("session")
        self.udp_port = data.get("udp_port")
        self._ws = ws
        self._reader_task = asyncio.create_task(self._reader_loop(), name="khaos-core-reader")
        logger.info("Connected to KhaOS Core at %s (session=%s)", self._url, self.session)

    async def _reader_loop(self) -> None:
        ws = self._ws
        assert ws is not None
        try:
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    logger.warning("Ignoring non-JSON message from Core")
                    continue

                msg_type = msg.get("type")
                if msg_type == "result":
                    req_id = msg.get("id")
                    fut = self._pending_results.pop(req_id, None) if req_id else None
                    if fut is not None and not fut.done():
                        fut.set_result(msg)
                elif msg_type == "actions":
                    fut = self._pending_actions
                    if fut is not None and not fut.done():
                        fut.set_result(list(msg.get("actions") or []))
                elif msg_type == "error":
                    logger.warning("Core error message: %s", msg)
                elif msg_type == "pong":
                    continue
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Core WebSocket reader stopped: %s", exc)
            self._fail_pending(ConnectionError(f"KhaOS Core connection lost: {exc}"))
        else:
            self._fail_pending(ConnectionError("KhaOS Core WebSocket closed"))
        finally:
            if self._ws is ws:
                self._ws = None

    def _fail_pending(self, exc: Exception) -> None:
        for fut in self._pending_results.values():
            if not fut.done():
                fut.set_exception(exc)
        self._pending_results.clear()
        if self._pending_actions is not None and not self._pending_actions.done():
            self._pending_actions.set_exception(exc)
        self._pending_actions = None

    def _require_ws(self) -> ClientConnection:
        if self._ws is None:
            raise CoreClientError("CoreClient is not connected")
        return self._ws

    async def list_actions(self) -> list[dict[str, Any]]:
        """Fetch registered action schemas from KhaOS Core."""
        ws = self._require_ws()
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[list[dict[str, Any]]] = loop.create_future()
        self._pending_actions = fut
        try:
            await ws.send(json.dumps({"type": "list_actions"}))
            return await asyncio.wait_for(fut, timeout=self._request_timeout_s)
        finally:
            if self._pending_actions is fut:
                self._pending_actions = None

    async def _ensure_connected(self) -> ClientConnection:
        if self._ws is None:
            try:
                await self.connect()
            except Exception as exc:
                raise CoreClientError(f"KhaOS Core bağlantısı kurulamadı: {exc}") from exc
        assert self._ws is not None
        return self._ws

    async def call(self, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Dispatch an action on KhaOS Core and return {'ok', 'data'|'error'}."""
        for attempt in range(2):
            ws = await self._ensure_connected()
            self._counter += 1
            req_id = f"brain-{self._counter}"
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[dict[str, Any]] = loop.create_future()
            self._pending_results[req_id] = fut

            payload = {
                "type": "action",
                "id": req_id,
                "name": name,
                "params": params or {},
            }
            try:
                await ws.send(json.dumps(payload))
                msg = await asyncio.wait_for(fut, timeout=self._request_timeout_s)
                break
            except TimeoutError as exc:
                raise CoreClientError(
                    f"'{name}' işlemi zaman aşımına uğradı ({self._request_timeout_s:.0f} sn)."
                ) from exc
            except (websockets.exceptions.ConnectionClosed, OSError) as exc:
                if self._ws is ws:
                    self._ws = None
                if attempt == 0:
                    logger.info("KhaOS Core bağlantısı yenileniyor (%s)...", exc)
                    continue
                raise CoreClientError(f"KhaOS Core bağlantısı koptu: {exc}") from exc
            finally:
                self._pending_results.pop(req_id, None)

        out: dict[str, Any] = {"ok": bool(msg.get("ok", False))}
        if "data" in msg:
            out["data"] = msg["data"]
        if "error" in msg:
            out["error"] = msg["error"]
        return out

    async def close(self) -> None:
        """Close the WebSocket connection and clean up pending futures."""
        if self._reader_task is not None:
            self._reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._reader_task
            self._reader_task = None

        if self._ws is not None:
            with contextlib.suppress(Exception):
                await self._ws.close()
            self._ws = None

        self._fail_pending(ConnectionError("CoreClient closed"))
