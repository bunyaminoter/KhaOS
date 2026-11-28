"""Developer WebSocket CLI client for KhaOS Core."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

import websockets

from khaos_core.config import load_settings


def _parse_kv_params(items: list[str]) -> dict[str, Any]:
    params: dict[str, Any] = {}
    for item in items:
        if "=" not in item:
            raise ValueError(f"Expected key=value parameter, got: {item!r}")
        key, raw_val = item.split("=", 1)
        try:
            val = json.loads(raw_val)
        except json.JSONDecodeError:
            val = raw_val
        params[key] = val
    return params


async def _run(args: argparse.Namespace) -> int:
    settings = load_settings()
    host = args.host or settings.host
    port = args.port or settings.ws_port
    token = args.token or settings.token
    uri = f"ws://{host}:{port}/ws"

    async with websockets.connect(uri) as ws:
        await ws.send(
            json.dumps(
                {
                    "type": "hello",
                    "token": token,
                    "client": "cli",
                    "version": "0.1.0",
                }
            )
        )
        welcome_raw = await ws.recv()
        welcome = json.loads(welcome_raw)
        if welcome.get("type") != "welcome":
            print(json.dumps(welcome, indent=2, ensure_ascii=False))
            return 1

        if args.list:
            await ws.send(json.dumps({"type": "list_actions"}))
            resp = json.loads(await ws.recv())
            print(json.dumps(resp, indent=2, ensure_ascii=False))
            return 0

        params = _parse_kv_params(args.params)
        await ws.send(
            json.dumps(
                {
                    "type": "action",
                    "id": "cli-1",
                    "name": args.action,
                    "params": params,
                }
            )
        )
        resp = json.loads(await ws.recv())
        print(json.dumps(resp, indent=2, ensure_ascii=False))
        return 0 if resp.get("ok") else 2


def main() -> int:
    parser = argparse.ArgumentParser(description="KhaOS Core WebSocket CLI client.")
    parser.add_argument("action", nargs="?", help="Action name, e.g. volume.get")
    parser.add_argument("params", nargs="*", help="Parameters as key=value pairs")
    parser.add_argument("--list", action="store_true", help="List available action schemas")
    parser.add_argument("--host", help="Server host (default from config)")
    parser.add_argument("--port", type=int, help="Server WS port (default from config)")
    parser.add_argument("--token", help="Override auth token")
    args = parser.parse_args()

    if not args.list and not args.action:
        parser.error("Provide an action name or --list")

    return asyncio.run(_run(args))


if __name__ == "__main__":
    sys.exit(main())
