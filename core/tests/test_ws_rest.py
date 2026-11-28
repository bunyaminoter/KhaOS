"""Integration tests for WebSocket and REST endpoints using fake backends."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionRegistry
from khaos_core.config import Settings
from khaos_core.server.app import create_app


@pytest.fixture
def client(settings: Settings, fake_ctx: ActionContext, registry: ActionRegistry) -> TestClient:
    """TestClient with ephemeral UDP port and fake OS backends."""
    settings.udp_port = 0
    app = create_app(settings=settings, ctx=fake_ctx, registry=registry, start_udp=True)
    with TestClient(app) as tc:
        yield tc


def test_rest_health_and_auth(client: TestClient, settings: Settings) -> None:
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"

    no_auth = client.get("/actions")
    assert no_auth.status_code == 401

    bad_auth = client.get("/actions", headers={"X-KhaOS-Token": "wrong"})
    assert bad_auth.status_code == 401

    ok_actions = client.get("/actions", headers={"X-KhaOS-Token": settings.token})
    assert ok_actions.status_code == 200
    assert len(ok_actions.json()["actions"]) >= 15

    vol = client.post(
        "/actions/volume.get",
        headers={"X-KhaOS-Token": settings.token},
    )
    assert vol.status_code == 200
    assert vol.json() == {"ok": True, "data": {"level": 50, "muted": False}}

    missing = client.post(
        "/actions/unknown.action",
        headers={"X-KhaOS-Token": settings.token},
    )
    assert missing.status_code == 404

    danger = client.post(
        "/actions/system.sleep",
        headers={"X-KhaOS-Token": settings.token},
        json={},
    )
    assert danger.status_code == 400
    assert danger.json()["error"]["code"] == "confirmation_required"


def test_ws_auth_failed_closes_4401(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "hello", "token": "wrong-token", "client": "test"})
        err = ws.receive_json()
        assert err == {
            "type": "error",
            "code": "auth_failed",
            "message": "Invalid authentication token",
        }
        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws.receive_text()
        assert exc_info.value.code == 4401


def test_ws_non_hello_first_closes_4401(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "ping"})
        err = ws.receive_json()
        assert err["type"] == "error"
        assert err["code"] == "not_authenticated"
        with pytest.raises(WebSocketDisconnect) as exc_info:
            ws.receive_text()
        assert exc_info.value.code == 4401


def test_ws_full_lifecycle(client: TestClient, settings: Settings) -> None:
    sessions = client.app.state.sessions  # type: ignore[attr-defined]
    assert len(sessions) == 0

    with client.websocket_connect("/ws") as ws:
        ws.send_json(
            {
                "type": "hello",
                "token": settings.token,
                "client": "pytest",
                "version": "0.1.0",
            }
        )
        welcome = ws.receive_json()
        assert welcome["type"] == "welcome"
        assert len(welcome["session"]) == 16
        assert isinstance(welcome["udp_port"], int) and welcome["udp_port"] > 0
        assert len(sessions) == 1

        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}

        ws.send_json({"type": "list_actions"})
        actions_msg = ws.receive_json()
        assert actions_msg["type"] == "actions"
        assert any(a["name"] == "volume.set" for a in actions_msg["actions"])

        ws.send_json(
            {
                "type": "action",
                "id": "a1",
                "name": "volume.set",
                "params": {"level": 77},
            }
        )
        res = ws.receive_json()
        assert res == {
            "type": "result",
            "id": "a1",
            "ok": True,
            "data": {"level": 77, "muted": False},
        }

    assert len(sessions) == 0
