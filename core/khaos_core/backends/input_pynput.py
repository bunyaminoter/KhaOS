"""Pynput-backed mouse and keyboard controller with Win32 SendInput relative move."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from pynput.keyboard import Controller as KeyboardController
from pynput.keyboard import Key
from pynput.mouse import Button
from pynput.mouse import Controller as MouseController

from khaos_core.backends.base import normalize_key_name

INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001

_BUTTON_MAP: dict[str, Button] = {
    "left": Button.left,
    "right": Button.right,
    "middle": Button.middle,
}


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


_user32 = ctypes.WinDLL("user32", use_last_error=True)


def _resolve_pynput_key(key: str) -> Key | str:
    """Convert normalized key name to pynput Key enum or single character."""
    normalized = normalize_key_name(key)
    if len(normalized) == 1:
        return normalized
    if not hasattr(Key, normalized):
        raise ValueError(f"Unsupported key on this platform: {key!r}")
    return getattr(Key, normalized)


class PynputInputBackend:
    """Windows mouse and keyboard backend using Win32 SendInput + pynput."""

    def __init__(self) -> None:
        self._mouse = MouseController()
        self._keyboard = KeyboardController()

    def _get_position(self) -> tuple[int | None, int | None]:
        pos = self._mouse.position
        if pos is None:
            return None, None
        return int(pos[0]), int(pos[1])

    def move(self, dx: int, dy: int) -> tuple[int | None, int | None]:
        inp = INPUT(
            type=INPUT_MOUSE,
            union=_INPUT_UNION(
                mi=MOUSEINPUT(
                    dx=int(dx),
                    dy=int(dy),
                    mouseData=0,
                    dwFlags=MOUSEEVENTF_MOVE,
                    time=0,
                    dwExtraInfo=0,
                )
            ),
        )
        ctypes.set_last_error(0)
        sent = _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        if sent == 0:
            err = ctypes.get_last_error()
            if err == 5:
                raise RuntimeError(
                    "Input injection denied by Windows (error 5). "
                    "Run KhaOS Core from an interactive desktop session; "
                    "elevated (admin) foreground windows also block non-elevated input (UIPI)."
                )
            raise RuntimeError(f"SendInput failed (error {err}).")
        return self._get_position()

    def move_to(self, x: int, y: int) -> tuple[int | None, int | None]:
        self._mouse.position = (x, y)
        return self._get_position()

    def click(self, button: str = "left", double: bool = False) -> None:
        btn = _BUTTON_MAP.get(button)
        if btn is None:
            raise ValueError(f"Unknown mouse button: {button!r}")
        self._mouse.click(btn, 2 if double else 1)

    def mouse_button(self, button: str, state: str) -> None:
        btn = _BUTTON_MAP.get(button)
        if btn is None:
            raise ValueError(f"Unknown mouse button: {button!r}")
        if state == "up":
            self._mouse.release(btn)
        elif state == "down":
            self._mouse.press(btn)
        elif state == "click":
            self._mouse.click(btn, 1)
        elif state == "double":
            self._mouse.click(btn, 2)
        else:
            raise ValueError(f"Unknown button state: {state!r}")

    def scroll(self, dx: int, dy: int) -> None:
        self._mouse.scroll(dx, dy)

    def type_text(self, text: str) -> None:
        self._keyboard.type(text)

    def press(self, key: str) -> None:
        resolved = _resolve_pynput_key(key)
        self._keyboard.press(resolved)
        self._keyboard.release(resolved)

    def hotkey(self, keys: list[str]) -> None:
        resolved = [_resolve_pynput_key(k) for k in keys]
        for k in resolved:
            self._keyboard.press(k)
        for k in reversed(resolved):
            self._keyboard.release(k)
