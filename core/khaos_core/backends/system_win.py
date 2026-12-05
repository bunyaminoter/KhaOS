"""Windows system telemetry, power management, brightness, app, window, web, and clipboard backend."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import time
import webbrowser
from ctypes import wintypes
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import psutil
import screen_brightness_control as sbc

_URI_PATTERN = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:(?://.*)?$")
_DETACHED_FLAGS = (
    getattr(subprocess, "DETACHED_PROCESS", 0)
    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
)
_BREAKAWAY_FLAG = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0)


def _spawn_detached(cmd: list[str]) -> subprocess.Popen[Any]:
    """Launch a user application detached from KhaOS Core's process group and handles."""
    try:
        return subprocess.Popen(
            cmd,
            shell=False,
            close_fds=True,
            creationflags=_DETACHED_FLAGS | _BREAKAWAY_FLAG,
        )
    except OSError:
        return subprocess.Popen(
            cmd,
            shell=False,
            close_fds=True,
            creationflags=_DETACHED_FLAGS,
        )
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
_user32.IsIconic.argtypes = [wintypes.HWND]
_user32.IsIconic.restype = wintypes.BOOL
_user32.BringWindowToTop.argtypes = [wintypes.HWND]
_user32.BringWindowToTop.restype = wintypes.BOOL
_user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.SetForegroundWindow.restype = wintypes.BOOL
_user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
_user32.AttachThreadInput.restype = wintypes.BOOL
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.GetWindowRect.restype = wintypes.BOOL
_kernel32.GetCurrentThreadId.argtypes = []
_kernel32.GetCurrentThreadId.restype = wintypes.DWORD

_user32.OpenClipboard.argtypes = [wintypes.HWND]
_user32.OpenClipboard.restype = wintypes.BOOL
_user32.CloseClipboard.restype = wintypes.BOOL
_user32.EmptyClipboard.restype = wintypes.BOOL
_user32.GetClipboardData.argtypes = [wintypes.UINT]
_user32.GetClipboardData.restype = ctypes.c_void_p
_user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
_user32.SetClipboardData.restype = ctypes.c_void_p
_user32.EnumClipboardFormats.argtypes = [wintypes.UINT]
_user32.EnumClipboardFormats.restype = wintypes.UINT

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
            proc = _spawn_detached([str(launch_path)])
            return {"launched": launch, "pid": proc.pid, "method": "popen"}

        resolved = shutil.which(launch)
        if resolved:
            proc = _spawn_detached([resolved])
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
        if not webbrowser.open(url):
            raise RuntimeError("Tarayıcı adresi açamadı.")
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
            if len(items) >= 100:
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

    def _focus_browser_tab_uia(self, needle: str) -> dict[str, Any] | None:
        """Search open Chromium/browser windows via UIAutomation for a background tab matching needle."""
        browser_exes = {"chrome.exe", "msedge.exe", "opera.exe", "brave.exe", "firefox.exe"}
        browser_wins = [
            (hwnd, info)
            for hwnd, info in self._enumerate_windows()
            if str(info.get("process") or "").lower() in browser_exes
        ]
        if not browser_wins:
            return None
        try:
            import comtypes
            import comtypes.client

            comtypes.CoInitialize()
            try:
                comtypes.client.GetModule("UIAutomationCore.dll")
                from comtypes.gen import UIAutomationClient as uia

                automation = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
                tab_cond = automation.CreatePropertyCondition(
                    uia.UIA_ControlTypePropertyId, uia.UIA_TabItemControlTypeId
                )
                for hwnd, info in browser_wins:
                    root = automation.ElementFromHandle(hwnd)
                    if root is None:
                        continue
                    tabs = root.FindAll(uia.TreeScope_Descendants, tab_cond)
                    if tabs is None:
                        continue
                    for idx in range(tabs.Length):
                        tab = tabs.GetElement(idx)
                        tab_name = str(tab.CurrentName or "")
                        if needle in tab_name.lower():
                            self._bring_window_to_front(hwnd)
                            time.sleep(0.08)
                            selected = False
                            try:
                                pat = tab.GetCurrentPattern(uia.UIA_SelectionItemPatternId)
                                if pat is not None:
                                    pat.QueryInterface(uia.IUIAutomationSelectionItemPattern).Select()
                                    selected = True
                            except Exception:
                                selected = False
                            if not selected:
                                try:
                                    inv = tab.GetCurrentPattern(uia.UIA_InvokePatternId)
                                    if inv is not None:
                                        inv.QueryInterface(uia.IUIAutomationInvokePattern).Invoke()
                                        selected = True
                                except Exception:
                                    selected = False
                            if selected:
                                time.sleep(0.08)
                                return {"focused": True, **info, "tab": tab_name}
            finally:
                comtypes.CoUninitialize()
        except Exception:
            return None
        return None

    def focus_window(self, query: str) -> dict[str, Any]:
        needle = query.strip().lower()
        if not needle:
            raise ValueError("Window query cannot be empty")
        for hwnd, info in self._enumerate_windows():
            if needle in info["title"].lower() or needle in info["process"].lower():
                self._bring_window_to_front(hwnd)
                return {"focused": True, **info}
        tab_match = self._focus_browser_tab_uia(needle)
        if tab_match is not None:
            return tab_match
        raise ValueError(f"No matching window for {query!r}")

    def _bring_window_to_front(self, hwnd: Any) -> bool:
        """Reliably bring a window to foreground even from a background service process."""
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, _SW_RESTORE)
            time.sleep(0.08)

        target_pid = wintypes.DWORD()
        target_tid = _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(target_pid))
        cur_tid = _kernel32.GetCurrentThreadId()

        for _ in range(4):
            fg = _user32.GetForegroundWindow()
            fg_pid = wintypes.DWORD()
            fg_tid = _user32.GetWindowThreadProcessId(fg, ctypes.byref(fg_pid)) if fg else 0
            if fg and fg_pid.value == target_pid.value:
                return True

            attached_fg = False
            attached_target = False
            try:
                if fg_tid and fg_tid != cur_tid:
                    attached_fg = bool(_user32.AttachThreadInput(fg_tid, cur_tid, True))
                if target_tid and target_tid != cur_tid and target_tid != fg_tid:
                    attached_target = bool(_user32.AttachThreadInput(target_tid, cur_tid, True))
                _user32.BringWindowToTop(hwnd)
                _user32.SetForegroundWindow(hwnd)
            finally:
                if attached_target:
                    _user32.AttachThreadInput(target_tid, cur_tid, False)
                if attached_fg:
                    _user32.AttachThreadInput(fg_tid, cur_tid, False)

            time.sleep(0.08)
            fg_after = _user32.GetForegroundWindow()
            fg_after_pid = wintypes.DWORD()
            if fg_after:
                _user32.GetWindowThreadProcessId(fg_after, ctypes.byref(fg_after_pid))
                if fg_after_pid.value == target_pid.value:
                    return True
        return False

    def _open_clipboard_retry(self, retries: int = 8, delay_s: float = 0.02) -> None:
        for attempt in range(max(1, retries)):
            if _user32.OpenClipboard(None):
                return
            if attempt + 1 < retries:
                time.sleep(delay_s)
        raise RuntimeError("Could not open Windows clipboard")

    def get_clipboard(self) -> str:
        self._open_clipboard_retry()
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

    def clipboard_has_image_or_files(self) -> bool:
        """Detect formats that cannot be restored by the text clipboard helper."""
        self._open_clipboard_retry()
        try:
            fmt = 0
            while True:
                fmt = _user32.EnumClipboardFormats(fmt)
                if not fmt:
                    return False
                if fmt in {2, 8, 15, 17}:  # CF_BITMAP, DIB, HDROP, DIBV5
                    return True
        finally:
            _user32.CloseClipboard()

    def set_clipboard(self, text: str) -> None:
        encoded = (text + "\0").encode("utf-16-le")
        self._open_clipboard_retry()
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
        # WhatsApp appends URI text to any existing draft. Keep the draft intact
        # and let the submission helper inspect it before entering anything.
        uri = f"whatsapp://send?phone={phone_digits}"
        os.startfile(uri)  # noqa: S606 - constructed WhatsApp URI with digits only
        return {"uri": f"whatsapp://send?phone={phone_digits}", "phone": phone_digits, "method": "uri"}

    def _pick_main_whatsapp_window(self) -> tuple[Any, dict[str, Any]] | None:
        candidates: list[tuple[int, Any, dict[str, Any]]] = []
        for hwnd, info in self._enumerate_windows():
            if not _matches_process_name(str(info.get("process", "")), "WhatsApp.exe"):
                continue
            rect = wintypes.RECT()
            area = 0
            if _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                w = max(0, rect.right - rect.left)
                h = max(0, rect.bottom - rect.top)
                if w < 400 or h < 300:
                    continue
                area = w * h
            candidates.append((area, hwnd, info))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0], reverse=True)
        _, hwnd, info = candidates[0]
        return hwnd, info

    def send_whatsapp_message(self, phone_digits: str, text: str, keyboard: Any, *, delay_s: float = 2.5) -> dict[str, Any]:
        """Open the selected chat, focus its exact draft, and verify submission."""
        from khaos_core.backends.whatsapp_uia import submit_message

        self.open_whatsapp_chat(phone_digits, text)
        time.sleep(max(0.5, delay_s))
        deadline = time.monotonic() + max(8.0, delay_s + 6.0)
        saw_window = False
        while time.monotonic() < deadline:
            picked = self._pick_main_whatsapp_window()
            if picked is not None:
                saw_window = True
                hwnd, win_info = picked
                target_pid = int(win_info["pid"])
                if not self._bring_window_to_front(hwnd):
                    time.sleep(0.25)
                    continue
                time.sleep(0.25)

                def can_type() -> bool:
                    foreground = _user32.GetForegroundWindow()
                    foreground_pid = wintypes.DWORD()
                    if foreground:
                        _user32.GetWindowThreadProcessId(foreground, ctypes.byref(foreground_pid))
                    return bool(foreground_pid.value) and foreground_pid.value == target_pid

                if not can_type():
                    time.sleep(0.2)
                    continue

                result = submit_message(hwnd, text, keyboard, self, can_type=can_type)
                return {"phone": phone_digits, **result}
            time.sleep(0.25)
        if saw_window:
            raise RuntimeError("WhatsApp odaklanamadı; yanlış pencereye tuş gönderilmedi.")
        raise RuntimeError("WhatsApp penceresi bulunamadı; mesaj gönderilmedi.")

    def capture_screen(self, max_width: int = 1280) -> dict[str, Any]:
        """Capture the primary monitor as a resized base64 PNG image."""
        from khaos_core.backends.screen_win import capture_primary_screen_png

        return capture_primary_screen_png(max_width=max_width)
