"""Single-instance Win32 mutex guard for KhaOS Launcher."""

from __future__ import annotations

import ctypes
import sys

_ERROR_ALREADY_EXISTS = 183
_MB_OK = 0x0
_MB_ICONINFORMATION = 0x40


class SingleInstanceLock:
    """Prevent multiple simultaneous KhaOS Launcher tray processes."""

    def __init__(self, name: str = "Local\\KhaOSLauncherMutex") -> None:
        self._name = name
        self._handle: int | None = None

    def acquire(self) -> bool:
        """Acquire mutex; return False if another instance already holds it."""
        if sys.platform != "win32":
            return True
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, self._name)
        if not handle:
            return True
        last_err = kernel32.GetLastError()
        if last_err == _ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False
        self._handle = int(handle)
        return True

    def release(self) -> None:
        """Release mutex handle if held."""
        if sys.platform != "win32" or self._handle is None:
            return
        ctypes.windll.kernel32.CloseHandle(self._handle)
        self._handle = None


def show_already_running_dialog() -> None:
    """Inform the user that KhaOS is already running in the system tray."""
    if sys.platform != "win32":
        return
    ctypes.windll.user32.MessageBoxW(
        None,
        "KhaOS zaten sistem tepsisinde (sağ alt köşe) çalışıyor.",
        "KhaOS",
        _MB_OK | _MB_ICONINFORMATION,
    )
