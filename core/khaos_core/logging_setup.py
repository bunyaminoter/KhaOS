"""Logging configuration for KhaOS Core."""

from __future__ import annotations

import logging

from khaos_core.config import get_config_dir


def setup_logging(level: str = "INFO") -> None:
    """Configure root logger formatting, console level, and persistent error file."""
    numeric = getattr(logging, level.upper(), logging.INFO)
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    try:
        logs_dir = get_config_dir() / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        err_handler = logging.FileHandler(logs_dir / "errors.log", encoding="utf-8")
        err_handler.setLevel(logging.ERROR)
        err_handler.setFormatter(
            logging.Formatter("%(asctime)s [ERROR] %(name)s: %(message)s")
        )
        handlers.append(err_handler)
    except OSError:
        pass

    logging.basicConfig(
        level=numeric,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
        force=True,
    )
    logging.getLogger("screen_brightness_control").setLevel(logging.ERROR)
