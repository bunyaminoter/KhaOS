"""WebSocket connection handler for KhaOS Core."""

from __future__ import annotations

import logging
import secrets

from fastapi import WebSocket, WebSocketDisconnect

from khaos_core import __version__
from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionRegistry
from khaos_core.config import Settings
from khaos_core.server.protocol import (
    ActionMessage,
    HelloMessage,
    ListActionsMessage,
    PingMessage,
    parse_ws_message,
)
from khaos_core.server.sessions import SessionStore

logger = logging.getLogger(__name__)


async def handle_websocket(
    ws: WebSocket,
    *,
    settings: Settings,
    registry: ActionRegistry,
    ctx: ActionContext,
    sessions: SessionStore,
    udp_port: int | None = None,
) -> None:
    """Authenticate and serve a WebSocket client session."""
    await ws.accept()
    active_udp_port = udp_port if udp_port is not None else settings.udp_port

    try:
        first_raw = await ws.receive_text()
    except WebSocketDisconnect:
        return

    raw_obj, msg, err = parse_ws_message(first_raw)
    if not isinstance(msg, HelloMessage):
        if isinstance(raw_obj, dict) and raw_obj.get("type") != "hello":
            await ws.send_json(
                {
                    "type": "error",
                    "code": "not_authenticated",
                    "message": "First message must be 'hello'",
                }
            )
        else:
            await ws.send_json(
                {
                    "type": "error",
                    "code": "bad_message",
                    "message": err or "Invalid hello message",
                }
            )
        await ws.close(code=4401)
        return

    if not secrets.compare_digest(msg.token, settings.token):
        logger.warning("Rejected WebSocket auth from client=%s", msg.client)
        await ws.send_json(
            {
                "type": "error",
                "code": "auth_failed",
                "message": "Invalid authentication token",
            }
        )
        await ws.close(code=4401)
        return

    remote_ip = ws.client.host if ws.client else ""
    session = sessions.create(client=msg.client, version=msg.version, remote_ip=remote_ip)
    logger.info("WebSocket connected: client=%s ip=%s session=%s", msg.client, remote_ip, session.session_hex)

    await ws.send_json(
        {
            "type": "welcome",
            "session": session.session_hex,
            "udp_port": active_udp_port,
            "server_version": __version__,
        }
    )

    try:
        while True:
            raw_text = await ws.receive_text()
            _, cmd, cmd_err = parse_ws_message(raw_text)

            if cmd is None:
                await ws.send_json(
                    {
                        "type": "error",
                        "code": "bad_message",
                        "message": cmd_err or "Invalid message",
                    }
                )
                continue

            if isinstance(cmd, PingMessage):
                await ws.send_json({"type": "pong"})
            elif isinstance(cmd, ListActionsMessage):
                await ws.send_json(
                    {
                        "type": "actions",
                        "actions": registry.list_schemas(),
                    }
                )
            elif isinstance(cmd, ActionMessage):
                result = await registry.dispatch(ctx, cmd.name, cmd.params)
                payload: dict[str, object] = {
                    "type": "result",
                    "id": cmd.id,
                    "ok": result.ok,
                }
                if result.data is not None:
                    payload["data"] = result.data
                if result.error is not None:
                    payload["error"] = result.error.model_dump()
                await ws.send_json(payload)
            elif isinstance(cmd, HelloMessage):
                await ws.send_json(
                    {
                        "type": "error",
                        "code": "bad_message",
                        "message": "Already authenticated",
                    }
                )
    except WebSocketDisconnect:
        logger.info("WebSocket disconnected: session=%s", session.session_hex)
    finally:
        sessions.remove(session.session_bytes)
