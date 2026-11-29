"""Windows system telemetry, power management, brightness, app, window, web, and clipboard backend."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import webbrowser
from ctypes import wintypes
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import psutil
import screen_brightness_control as sbc

_URI_PATTERN = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:(?://.*)?$")
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002
_GMEM_ZEROINIT = 0x0040
_SW_RESTORE = 9

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32

_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.IsWindowVisible.argtypes = [wintypes.HWND]
_user32.IsWindowVisible.restype = wintypes.BOOL
_user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
_user32.GetWindowTextLengthW.restype = ctypes.c_int
_user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.ShowWindow.restype = wintypes.BOOL
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.SetForegroundWindow.restype = wintypes.BOOL

_user32.OpenClipboard.argtypes = [wintypes.HWND]
_user32.OpenClipboard.restype = wintypes.BOOL
_user32.CloseClipboard.restype = wintypes.BOOL
_user32.EmptyClipboard.restype = wintypes.BOOL
_user32.GetClipboardData.argtypes = [wintypes.UINT]
_user32.GetClipboardData.restype = ctypes.c_void_p
_user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
_user32.SetClipboardData.restype = ctypes.c_void_p

_kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_kernel32.GlobalAlloc.restype = ctypes.c_void_p
_kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
_kernel32.GlobalLock.restype = ctypes.c_void_p
_kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
_kernel32.GlobalUnlock.restype = wintypes.BOOL
_kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
_kernel32.GlobalFree.restype = ctypes.c_void_p

_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _read_window_info(hwnd: Any) -> dict[str, Any] | None:
    if not hwnd:
        return None
    length = _user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return None
    buf = ctypes.create_unicode_buffer(length + 1)
    _user32.GetWindowTextW(hwnd, buf, length + 1)
    title = buf.value.strip()
    if not title:
        return None

    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc_name = ""
    if pid.value:
        try:
            proc_name = psutil.Process(pid.value).name()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            proc_name = ""
    return {"title": title, "process": proc_name, "pid": int(pid.value)}


def _matches_process_name(proc_name: str, target: str) -> bool:
    """Match exact exe names as well as Microsoft Store suffixed processes (e.g. WhatsApp.Root.exe)."""
    name = proc_name.lower()
    t = target.lower()
    if name == t:
        return True
    if t.endswith(".exe"):
        stem = t[:-4]
        if stem and name.startswith(f"{stem}.") and name.endswith(".exe"):
            return True
    return False


class WindowsSystemBackend:
    """Concrete Windows system backend."""

    def get_stats(self) -> dict[str, Any]:
        cpu_percent = psutil.cpu_percent(interval=0.1)
        mem = psutil.virtual_memory()
        battery = psutil.sensors_battery()
        battery_info: dict[str, Any] | None = None
        if battery is not None:
            battery_info = {
                "percent": round(battery.percent, 1),
                "plugged_in": bool(battery.power_plugged),
                "secs_left": battery.secsleft if battery.secsleft >= 0 else None,
            }
        return {
            "cpu_percent": round(cpu_percent, 1),
            "ram_percent": round(mem.percent, 1),
            "ram_used_gb": round(mem.used / (1024**3), 2),
            "ram_total_gb": round(mem.total / (1024**3), 2),
            "battery": battery_info,
        }

    def lock(self) -> None:
        ok = ctypes.windll.user32.LockWorkStation()
        if not ok:
            raise RuntimeError("LockWorkStation failed")

    def sleep(self) -> None:
        ok = ctypes.windll.powrprof.SetSuspendState(0, 1, 0)
        if not ok:
            raise RuntimeError("SetSuspendState failed")

    def shutdown(self, delay_s: int = 60) -> None:
        subprocess.run(["shutdown", "/s", "/t", str(int(delay_s))], check=True, shell=False)

    def cancel_shutdown(self) -> None:
        subprocess.run(["shutdown", "/a"], check=True, shell=False)

    def get_brightness(self) -> dict[str, Any]:
        levels = sbc.get_brightness()
        if not levels:
            raise RuntimeError("No controllable displays found")
        return {"level": int(levels[0]), "displays": [int(x) for x in levels]}

    def set_brightness(self, level: int) -> dict[str, Any]:
        clamped = max(0, min(100, int(level)))
        sbc.set_brightness(clamped)
        return self.get_brightness()

    def open_app(self, launch: str) -> dict[str, Any]:
        if _URI_PATTERN.match(launch):
            os.startfile(launch)  # noqa: S606 - whitelisted alias URI only
            return {"launched": launch, "method": "uri"}

        launch_path = Path(launch)
        if launch_path.is_file():
            proc = subprocess.Popen([str(launch_path)], shell=False)
            return {"launched": launch, "pid": proc.pid, "method": "popen"}

        resolved = shutil.which(launch)
        if resolved:
            proc = subprocess.Popen([resolved], shell=False)
            return {"launched": launch, "pid": proc.pid, "method": "popen"}

        os.startfile(launch)  # noqa: S606 - whitelisted alias fallback
        return {"launched": launch, "method": "startfile"}

    def close_app(self, process_name: str) -> dict[str, Any]:
        target = process_name.lower()
        terminated = 0
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                name = (proc.info.get("name") or "").lower()
                if _matches_process_name(name, target):
                    proc.terminate()
                    terminated += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return {"process": process_name, "closed_count": terminated}

    def open_url(self, url: str) -> dict[str, Any]:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Only http/https URLs are allowed: {url!r}")
        webbrowser.open(url)
        return {"opened": url}

    def get_active_window(self) -> dict[str, Any]:
        hwnd = _user32.GetForegroundWindow()
        info = _read_window_info(hwnd)
        if info is None:
            return {"title": "", "process": "", "pid": 0}
        return info

    def _enumerate_windows(self) -> list[tuple[Any, dict[str, Any]]]:
        items: list[tuple[Any, dict[str, Any]]] = []

        def _cb(hwnd: Any, lparam: int) -> bool:
            if len(items) >= 30:
                return False
            if not _user32.IsWindowVisible(hwnd):
                return True
            info = _read_window_info(hwnd)
            if info is not None:
                items.append((hwnd, info))
            return True

        cb_fn = _WNDENUMPROC(_cb)
        _user32.EnumWindows(cb_fn, 0)
        return items

    def list_windows(self) -> list[dict[str, Any]]:
        return [info for _, info in self._enumerate_windows()]

    def focus_window(self, query: str) -> dict[str, Any]:
        needle = query.strip().lower()
        if not needle:
            raise ValueError("Window query cannot be empty")
        for hwnd, info in self._enumerate_windows():
            if needle in info["title"].lower() or needle in info["process"].lower():
                _user32.ShowWindow(hwnd, _SW_RESTORE)
                _user32.SetForegroundWindow(hwnd)
                return {"focused": True, **info}
        raise ValueError(f"No matching window for {query!r}")

    def get_clipboard(self) -> str:
        if not _user32.OpenClipboard(None):
            raise RuntimeError("Could not open Windows clipboard")
        try:
            handle = _user32.GetClipboardData(_CF_UNICODETEXT)
            if not handle:
                return ""
            ptr = _kernel32.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr)
            finally:
                _kernel32.GlobalUnlock(handle)
        finally:
            _user32.CloseClipboard()

    def set_clipboard(self, text: str) -> None:
        encoded = (text + "\0").encode("utf-16-le")
        if not _user32.OpenClipboard(None):
            raise RuntimeError("Could not open Windows clipboard")
        try:
            _user32.EmptyClipboard()
            hmem = _kernel32.GlobalAlloc(_GMEM_MOVEABLE | _GMEM_ZEROINIT, len(encoded))
            if not hmem:
                raise RuntimeError("GlobalAlloc failed for clipboard")
            ptr = _kernel32.GlobalLock(hmem)
            if not ptr:
                _kernel32.GlobalFree(hmem)
                raise RuntimeError("GlobalLock failed for clipboard")
            try:
                ctypes.memmove(ptr, encoded, len(encoded))
            finally:
                _kernel32.GlobalUnlock(hmem)
            if not _user32.SetClipboardData(_CF_UNICODETEXT, hmem):
                _kernel32.GlobalFree(hmem)
                raise RuntimeError("SetClipboardData failed")
        finally:
            _user32.CloseClipboard()

    def open_whatsapp_chat(self, phone_digits: str, text: str) -> dict[str, Any]:
        uri = f"whatsapp://send?phone={phone_digits}&text={quote(text)}"
        os.startfile(uri)  # noqa: S606 - constructed WhatsApp URI with digits + encoded text
        return {"uri": f"whatsapp://send?phone={phone_digits}", "phone": phone_digits, "method": "uri"}
