"""FastAPI application factory with WebSocket, REST, and UDP lifespan."""

from __future__ import annotations

import asyncio
import logging
import secrets
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket
from fastapi.responses import JSONResponse

from khaos_core import __version__
from khaos_core.actions import ActionRegistry, build_registry
from khaos_core.actions.context import ActionContext, create_live_context
from khaos_core.config import Settings, load_settings
from khaos_core.server.sessions import SessionStore
from khaos_core.server.udp import KhaOSUdpProtocol
from khaos_core.server.ws import handle_websocket

logger = logging.getLogger(__name__)

_ERROR_STATUS_MAP: dict[str, int] = {
    "unknown_action": 404,
    "invalid_params": 422,
    "confirmation_required": 400,
    "action_failed": 500,
}


def create_app(
    settings: Settings | None = None,
    ctx: ActionContext | None = None,
    registry: ActionRegistry | None = None,
    *,
    start_udp: bool = True,
) -> FastAPI:
    """Build and configure the KhaOS Core FastAPI application."""
    cfg = settings or load_settings()
    owns_ctx = ctx is None
    action_ctx = ctx or create_live_context(cfg)
    action_registry = registry or build_registry()
    sessions = SessionStore()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        udp_transport = None
        bound_udp_port = cfg.udp_port
        if start_udp:
            loop = asyncio.get_running_loop()
            udp_transport, _ = await loop.create_datagram_endpoint(
                lambda: KhaOSUdpProtocol(sessions, action_ctx.input),
                local_addr=(cfg.host, cfg.udp_port),
            )
            sockname = udp_transport.get_extra_info("sockname")
            if sockname:
                bound_udp_port = int(sockname[1])
            logger.info("UDP server listening on %s:%d", cfg.host, bound_udp_port)

        app.state.udp_port = bound_udp_port
        try:
            yield
        finally:
            if udp_transport is not None:
                udp_transport.close()
            if owns_ctx:
                action_ctx.close()

    app = FastAPI(title="KhaOS Core", version=__version__, lifespan=lifespan)
    app.state.settings = cfg
    app.state.ctx = action_ctx
    app.state.registry = action_registry
    app.state.sessions = sessions
    app.state.udp_port = cfg.udp_port

    def require_token(
        x_khaos_token: str | None = Header(default=None, alias="X-KhaOS-Token"),
    ) -> None:
        if not x_khaos_token or not secrets.compare_digest(x_khaos_token, cfg.token):
            raise HTTPException(status_code=401, detail="Invalid or missing X-KhaOS-Token")

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/status", dependencies=[Depends(require_token)])
    async def status() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": __version__,
            "host": cfg.host,
            "ws_port": cfg.ws_port,
            "udp_port": app.state.udp_port,
            "actions_count": len(action_registry.list_schemas()),
            "contacts_count": len(cfg.contacts),
            "clients": sessions.list_sessions(),
        }

    @app.get("/actions", dependencies=[Depends(require_token)])
    async def list_actions() -> dict[str, Any]:
        return {"actions": action_registry.list_schemas()}

    @app.post("/actions/{name}", dependencies=[Depends(require_token)])
    async def run_action(name: str, request: Request) -> JSONResponse:
        raw_body = await request.body()
        if not raw_body:
            params: Any = {}
        else:
            try:
                params = await request.json()
            except Exception as exc:
                return JSONResponse(
                    status_code=400,
                    content={
                        "ok": False,
                        "error": {"code": "bad_message", "message": f"Invalid JSON body: {exc}"},
                    },
                )

        result = await action_registry.dispatch(action_ctx, name, params)
        if result.ok:
            return JSONResponse(status_code=200, content=result.model_dump(exclude_none=True))

        err_code = result.error.code if result.error else "action_failed"
        status_code = _ERROR_STATUS_MAP.get(err_code, 500)
        return JSONResponse(status_code=status_code, content=result.model_dump(exclude_none=True))

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await handle_websocket(
            ws,
            settings=cfg,
            registry=action_registry,
            ctx=action_ctx,
            sessions=sessions,
            udp_port=app.state.udp_port,
        )

    return app
