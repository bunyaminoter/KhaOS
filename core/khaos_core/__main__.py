"""CLI entrypoint for KhaOS Core server."""

from __future__ import annotations

import argparse
import logging

import uvicorn

from khaos_core import __version__
from khaos_core.config import get_config_path, load_settings, mask_token
from khaos_core.logging_setup import setup_logging
from khaos_core.server.app import create_app


def build_parser() -> argparse.ArgumentParser:
    """Create CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="khaos-core",
        description="Run the KhaOS Core PC automation server (WebSocket, UDP, REST).",
    )
    parser.add_argument("--host", help="Bind host (default from config, usually 127.0.0.1)")
    parser.add_argument("--ws-port", type=int, help="WebSocket/REST HTTP port (default 8765)")
    parser.add_argument("--udp-port", type=int, help="UDP stream port (default 8766)")
    parser.add_argument(
        "--show-token",
        action="store_true",
        help="Print the full authentication token at startup",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    """Parse arguments, load config, and start uvicorn server."""
    args = build_parser().parse_args(argv)
    settings = load_settings()

    if args.host:
        settings.host = args.host
    if args.ws_port is not None:
        settings.ws_port = args.ws_port
    if args.udp_port is not None:
        settings.udp_port = args.udp_port

    setup_logging(settings.log_level)
    logger = logging.getLogger("khaos_core")

    token_display = settings.token if args.show_token else mask_token(settings.token)
    logger.info("Starting KhaOS Core v%s", __version__)
    logger.info("Config: %s", get_config_path())
    logger.info("Auth token: %s", token_display)
    logger.info("WS/REST: http://%s:%d  |  UDP: %s:%d", settings.host, settings.ws_port, settings.host, settings.udp_port)

    app = create_app(settings=settings)
    config = uvicorn.Config(
        app,
        host=settings.host,
        port=settings.ws_port,
        log_level=settings.log_level.lower(),
        access_log=False,
    )
    server = uvicorn.Server(config)
    server.run()


if __name__ == "__main__":
    main()
