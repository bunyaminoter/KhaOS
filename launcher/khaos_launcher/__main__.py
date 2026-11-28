"""CLI entrypoint for KhaOS System Tray & Dashboard Launcher."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from khaos_launcher.gui import KhaOSDashboardWindow
from khaos_launcher.manager import ServiceManager
from khaos_launcher.paths import get_logs_dir, resolve_repo_root
from khaos_launcher.single_instance import SingleInstanceLock, signal_existing_instance
from khaos_launcher.tray import KhaOSTrayApp


def _resolve_startup_target(repo_root: Path) -> Path:
    dist_exe = repo_root / "launcher" / "dist" / "KhaOS.exe"
    if dist_exe.exists():
        return dist_exe
    return Path(sys.executable).resolve()


def main(argv: list[str] | None = None) -> None:
    """Acquire single-instance lock, start tray icon, and open dashboard window."""
    parser = argparse.ArgumentParser(prog="khaos-launcher")
    parser.add_argument(
        "--no-autostart",
        action="store_true",
        help="Open in stopped state without starting services",
    )
    parser.add_argument(
        "--minimized",
        action="store_true",
        help="Start hidden in the system tray (used at Windows logon)",
    )
    args = parser.parse_args(argv)

    lock = SingleInstanceLock()
    if not lock.acquire():
        signal_existing_instance()
        raise SystemExit(0)

    log_file = get_logs_dir() / "launcher.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8")],
    )

    try:
        repo_root = resolve_repo_root()
        startup_target = _resolve_startup_target(repo_root)
        ico_path = repo_root / "launcher" / "build" / "khaos.ico"
        manager = ServiceManager(repo_root)

        window = KhaOSDashboardWindow(manager, startup_target, ico_path=ico_path)
        tray = KhaOSTrayApp(
            manager,
            startup_target=startup_target,
            auto_start=not args.no_autostart,
            on_show_panel=window.show_threadsafe,
            on_state_update=window.set_state,
            on_exit=window.destroy_threadsafe,
        )
        lock.start_show_listener(window.show_threadsafe)
        tray.start_detached()
        try:
            window.mainloop(start_minimized=args.minimized)
        finally:
            tray.stop_icon()
            manager.stop_all()
    finally:
        lock.release()


if __name__ == "__main__":
    main()
