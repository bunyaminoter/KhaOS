"""Windows system tray UI for KhaOS Launcher."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pystray

from khaos_launcher.icon import create_status_image
from khaos_launcher.manager import ServiceManager, ServiceState
from khaos_launcher.paths import get_logs_dir
from khaos_launcher.startup import disable_startup, enable_startup, is_startup_enabled

logger = logging.getLogger(__name__)

_STATUS_LABELS: dict[ServiceState, str] = {
    "running": "Durum: Çalışıyor (Hey KhaOS aktif)",
    "starting": "Durum: Başlatılıyor...",
    "stopped": "Durum: Oyun Modu / Kapalı (GPU boş)",
}


class KhaOSTrayApp:
    """Manages the pystray icon and dispatches user menu actions."""

    def __init__(
        self,
        manager: ServiceManager,
        startup_target: Path,
        *,
        auto_start: bool = True,
        on_show_panel: Callable[[], None] | None = None,
        on_state_update: Callable[[ServiceState], None] | None = None,
        on_exit: Callable[[], None] | None = None,
    ) -> None:
        self._manager = manager
        self._startup_target = startup_target
        self._auto_start = auto_start
        self._on_show_panel = on_show_panel
        self._on_state_update = on_state_update
        self._on_exit = on_exit
        self._icon: pystray.Icon | None = None
        self._worker_lock = threading.Lock()

        self._manager._on_state_change = self._on_state_change

    def _on_state_change(self, state: ServiceState) -> None:
        if self._on_state_update is not None:
            self._on_state_update(state)
        if self._icon is None:
            return
        try:
            self._icon.icon = create_status_image(state)
            self._icon.title = f"KhaOS — {_STATUS_LABELS[state]}"
            self._icon.update_menu()
        except Exception as exc:
            logger.debug("Tray icon refresh skipped: %s", exc)

    def _run_async(self, fn: Any) -> None:
        def _worker() -> None:
            with self._worker_lock:
                fn()

        threading.Thread(target=_worker, daemon=True).start()

    def _handle_show_panel(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        if self._on_show_panel is not None:
            self._on_show_panel()

    def _handle_start(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        self._run_async(self._manager.start_all)

    def _handle_stop(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        self._run_async(self._manager.stop_all)

    def _handle_restart(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        self._run_async(self._manager.restart_all)

    def _handle_toggle_startup(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        if is_startup_enabled():
            disable_startup()
        else:
            enable_startup(self._startup_target)
        if self._icon is not None:
            self._icon.update_menu()
        if self._on_state_update is not None:
            self._on_state_update(self._manager.state)

    def _handle_open_logs(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        logs = get_logs_dir()
        if hasattr(os, "startfile"):
            os.startfile(str(logs))

    def _handle_exit(self, icon: pystray.Icon, item: pystray.MenuItem) -> None:
        self._manager.stop_all()
        icon.stop()
        if self._on_exit is not None:
            self._on_exit()

    def _build_menu(self) -> pystray.Menu:
        items: list[Any] = []
        if self._on_show_panel is not None:
            items.append(
                pystray.MenuItem("Paneli Göster", self._handle_show_panel, default=True)
            )
            items.append(pystray.Menu.SEPARATOR)

        items.extend(
            [
                pystray.MenuItem(
                    lambda item: _STATUS_LABELS.get(self._manager.state, "Durum: Bilinmiyor"),
                    lambda icon, item: None,
                    enabled=False,
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "KhaOS'u Başlat",
                    self._handle_start,
                    enabled=lambda item: self._manager.state == "stopped",
                ),
                pystray.MenuItem(
                    "Oyun Modu / Durdur (GPU Boşalt)",
                    self._handle_stop,
                    enabled=lambda item: self._manager.state != "stopped",
                ),
                pystray.MenuItem("Yeniden Başlat", self._handle_restart),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "Windows Başlangıcında Çalıştır",
                    self._handle_toggle_startup,
                    checked=lambda item: is_startup_enabled(),
                ),
                pystray.MenuItem("Log Klasörünü Aç", self._handle_open_logs),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Çıkış", self._handle_exit),
            ]
        )
        return pystray.Menu(*items)

    def _create_icon(self) -> pystray.Icon:
        initial_state: ServiceState = "starting" if self._auto_start else "stopped"
        self._icon = pystray.Icon(
            "KhaOS",
            icon=create_status_image(initial_state),
            title="KhaOS",
            menu=self._build_menu(),
        )
        return self._icon

    def start_detached(self) -> None:
        """Run the system tray icon on a background thread (used alongside Tkinter GUI)."""
        icon = self._create_icon()

        def _setup(ic: pystray.Icon) -> None:
            ic.visible = True
            if self._auto_start:
                self._run_async(self._manager.start_all)

        icon.run_detached(setup=_setup)

    def stop_icon(self) -> None:
        """Stop tray icon if active."""
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                pass
