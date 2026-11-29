"""Single-instance Win32 mutex and show-window signal guard for KhaOS Launcher."""

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable
from ctypes import wintypes

_ERROR_ALREADY_EXISTS = 183
_EVENT_MODIFY_STATE = 0x0002
_WAIT_OBJECT_0 = 0

if sys.platform == "win32":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateMutexW.restype = ctypes.c_void_p
    _kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateEventW.restype = ctypes.c_void_p
    _kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.OpenEventW.restype = ctypes.c_void_p
    _kernel32.SetEvent.argtypes = [ctypes.c_void_p]
    _kernel32.SetEvent.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
else:
    _kernel32 = None


class SingleInstanceLock:
    """Prevent multiple simultaneous KhaOS Launcher tray processes."""

    def __init__(
        self,
        name: str = "Local\\KhaOSLauncherMutex",
        event_name: str = "Local\\KhaOSLauncherShowEvent",
    ) -> None:
        self._name = name
        self._event_name = event_name
        self._handle: int | None = None
        self._event_handle: int | None = None
        self._stop_event = threading.Event()
        self._listener_thread: threading.Thread | None = None

    def acquire(self) -> bool:
        """Acquire mutex; return False if another instance already holds it."""
        if sys.platform != "win32" or _kernel32 is None:
            return True
        ctypes.set_last_error(0)
        handle = _kernel32.CreateMutexW(None, False, self._name)
        last_err = ctypes.get_last_error()
        if not handle:
            return True
        if last_err == _ERROR_ALREADY_EXISTS:
            _kernel32.CloseHandle(handle)
            return False
        self._handle = int(handle)
        ev = _kernel32.CreateEventW(None, False, False, self._event_name)
        if ev:
            self._event_handle = int(ev)
        return True

    def start_show_listener(self, on_show: Callable[[], None]) -> None:
        """Listen in background for show-window signals from secondary launches."""
        if sys.platform != "win32" or _kernel32 is None or not self._event_handle:
            return

        ev_handle = self._event_handle

        def _watch() -> None:
            while not self._stop_event.is_set():
                res = _kernel32.WaitForSingleObject(ev_handle, 500)
                if self._stop_event.is_set():
                    break
                if res == _WAIT_OBJECT_0:
                    try:
                        on_show()
                    except Exception:
                        pass

        self._listener_thread = threading.Thread(target=_watch, daemon=True)
        self._listener_thread.start()

    def release(self) -> None:
        """Release mutex and event handles if held."""
        self._stop_event.set()
        if sys.platform != "win32" or _kernel32 is None:
            return
        if self._event_handle is not None:
            _kernel32.SetEvent(self._event_handle)
            _kernel32.CloseHandle(self._event_handle)
            self._event_handle = None
        if self._handle is not None:
            _kernel32.CloseHandle(self._handle)
            self._handle = None


def signal_existing_instance(event_name: str = "Local\\KhaOSLauncherShowEvent") -> bool:
    """Signal an already-running KhaOS Launcher instance to bring its window to front."""
    if sys.platform != "win32" or _kernel32 is None:
        return False
    handle = _kernel32.OpenEventW(_EVENT_MODIFY_STATE, False, event_name)
    if not handle:
        return False
    try:
        _kernel32.SetEvent(handle)
    finally:
        _kernel32.CloseHandle(handle)
    return True
