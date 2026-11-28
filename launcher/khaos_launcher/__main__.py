"""CLI entrypoint for KhaOS System Tray Launcher."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from khaos_launcher.manager import ServiceManager
from khaos_launcher.paths import get_logs_dir, resolve_repo_root
from khaos_launcher.single_instance import SingleInstanceLock, show_already_running_dialog
from khaos_launcher.tray import KhaOSTrayApp


def _resolve_startup_target(repo_root: Path) -> Path:
    if getattr(sys, "frozen", False):
        dist_exe = repo_root / "launcher" / "dist" / "KhaOS.exe"
        if dist_exe.exists():
            return dist_exe
        return Path(sys.executable).resolve()
    dist_exe = repo_root / "launcher" / "dist" / "KhaOS.exe"
    return dist_exe if dist_exe.exists() else Path(sys.executable).resolve()


def main(argv: list[str] | None = None) -> None:
    """Acquire single-instance lock and run the KhaOS system tray app."""
    parser = argparse.ArgumentParser(prog="khaos-launcher")
    parser.add_argument(
        "--no-autostart",
        action="store_true",
        help="Open tray icon in stopped state without starting services",
    )
    args = parser.parse_args(argv)

    lock = SingleInstanceLock()
    if not lock.acquire():
        show_already_running_dialog()
        raise SystemExit(0)

    log_file = get_logs_dir() / "launcher.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8")],
    )

    try:
        repo_root = resolve_repo_root()
        manager = ServiceManager(repo_root)
        app = KhaOSTrayApp(
            manager,
            startup_target=_resolve_startup_target(repo_root),
            auto_start=not args.no_autostart,
        )
        app.run()
    finally:
        lock.release()


if __name__ == "__main__":
    main()
