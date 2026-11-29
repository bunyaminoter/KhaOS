"""Modern WebView2 desktop Control Center window with close-to-tray persistence."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from khaos_launcher.manager import ServiceManager, ServiceState
from khaos_launcher.ui_server import LocalUIServer

logger = logging.getLogger(__name__)

_NOISY_SUBSTRINGS = (
    "faster_whisper: Processing audio",
    "faster_whisper: VAD filter",
    "httpx2: HTTP Request:",
    "httpx: HTTP Request:",
)


def classify_log_line(line: str) -> tuple[str, bool]:
    """Classify a brain.log line into (tag, is_non_wake_heard)."""
    stripped = line.strip()
    if not stripped:
        return ("skip", False)
    if any(tok in stripped for tok in _NOISY_SUBSTRINGS):
        return ("skip", False)
    if "Wake-word eşleşmedi, duyulan:" in stripped:
        return ("heard", True)
    if "🎤 Sen:" in stripped:
        return ("user", False)
    if "🤖 KhaOS:" in stripped:
        return ("assistant", False)
    if "⚡ Uyandırma" in stripped or "Wake-word + tek nefeste" in stripped:
        return ("wake", False)
    if "[ERROR]" in stripped or "[WARNING]" in stripped or "Komut algılanmadı" in stripped or "Traceback" in stripped:
        return ("warn", False)
    if (
        "STT hazır" in stripped
        or "KhaOS Brain dinlemede" in stripped
        or "BrainHttpBridge listening" in stripped
        or "Connected to KhaOS Core" in stripped
        or "Wake ack audio cached" in stripped
    ):
        return ("info", False)
    return ("plain", False)


class KhaOSDashboardWindow:
    """Edge WebView2 Control Center window that minimizes to system tray on close ('X')."""

    def __init__(
        self,
        manager: ServiceManager,
        startup_target: Path,
        *,
        ico_path: Path | None = None,
    ) -> None:
        self._manager = manager
        self._startup_target = startup_target
        self._ico_path = ico_path
        self._server = LocalUIServer(manager, startup_target)
        self._window: Any = None
        self._force_quit = False

    def set_state(self, state: ServiceState) -> None:
        """Accept service state callback from Tray/Manager (UI also polls /api/snapshot)."""
        logger.debug("Dashboard notified of service state: %s", state)

    def show_threadsafe(self) -> None:
        """Restore and focus the Control Center window from any background thread."""
        win = self._window
        if win is None:
            return
        try:
            win.show()
            win.restore()
        except Exception as exc:
            logger.debug("Window show failed: %s", exc)

    def hide(self) -> None:
        """Hide window cleanly to system tray without stopping background services."""
        win = self._window
        if win is not None:
            try:
                win.hide()
            except Exception as exc:
                logger.debug("Window hide failed: %s", exc)

    def destroy_threadsafe(self) -> None:
        """Close local UI server and destroy the WebView window permanently on tray Exit."""
        self._force_quit = True
        self._server.stop()
        win = self._window
        if win is not None:
            try:
                win.destroy()
            except Exception as exc:
                logger.debug("Window destroy failed: %s", exc)

    def _on_closing(self) -> bool:
        if self._force_quit:
            self._server.stop()
            return True
        self.hide()
        return False

    def mainloop(self, *, start_minimized: bool = False) -> None:
        """Start local Control Center server and run Edge WebView2 event loop."""
        import webview

        self._server.start()
        try:
            self._window = webview.create_window(
                "KhaOS Control Center",
                url=self._server.index_url,
                width=1220,
                height=770,
                min_size=(960, 620),
                background_color="#05060A",
                hidden=start_minimized,
            )
            self._window.events.closing += self._on_closing
            webview.start(gui="edgechromium", debug=False)
        finally:
            self._server.stop()
            self._window = None
