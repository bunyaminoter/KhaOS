"""Backend protocols and shared key validation for OS abstraction."""

from __future__ import annotations

from typing import Any, Protocol

SPECIAL_KEY_ALIASES: dict[str, str] = {
    "ctrl": "ctrl_l",
    "control": "ctrl_l",
    "ctrl_l": "ctrl_l",
    "ctrl_r": "ctrl_r",
    "alt": "alt_l",
    "alt_l": "alt_l",
    "alt_r": "alt_r",
    "alt_gr": "alt_gr",
    "shift": "shift",
    "shift_l": "shift_l",
    "shift_r": "shift_r",
    "win": "cmd",
    "cmd": "cmd",
    "super": "cmd",
    "esc": "esc",
    "escape": "esc",
    "enter": "enter",
    "return": "enter",
    "space": "space",
    "tab": "tab",
    "backspace": "backspace",
    "delete": "delete",
    "del": "delete",
    "insert": "insert",
    "home": "home",
    "end": "end",
    "page_up": "page_up",
    "pageup": "page_up",
    "page_down": "page_down",
    "pagedown": "page_down",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "caps_lock": "caps_lock",
    "print_screen": "print_screen",
    "pause": "pause",
    **{f"f{i}": f"f{i}" for i in range(1, 21)},
}


def normalize_key_name(key: str) -> str:
    """Validate and normalize a key name, returning single char or pynput Key attr."""
    if not key:
        raise ValueError("Key cannot be empty")
    if len(key) == 1:
        return key
    normalized = key.strip().lower()
    if normalized in SPECIAL_KEY_ALIASES:
        return SPECIAL_KEY_ALIASES[normalized]
    raise ValueError(f"Unknown key: {key!r}")


class InputBackend(Protocol):
    """Mouse and keyboard control interface."""

    def move(self, dx: int, dy: int) -> tuple[int | None, int | None]: ...

    def move_to(self, x: int, y: int) -> tuple[int | None, int | None]: ...

    def click(self, button: str = "left", double: bool = False) -> None: ...

    def mouse_button(self, button: str, state: str) -> None: ...

    def scroll(self, dx: int, dy: int) -> None: ...

    def type_text(self, text: str) -> None: ...

    def press(self, key: str) -> None: ...

    def hotkey(self, keys: list[str]) -> None: ...


class AudioBackend(Protocol):
    """System master audio control interface."""

    def get_volume(self) -> dict[str, Any]: ...

    def set_volume(self, level: int) -> dict[str, Any]: ...

    def set_mute(self, state: bool | None) -> dict[str, Any]: ...

    def close(self) -> None: ...


class MediaBackend(Protocol):
    """Media playback control and metadata interface."""

    def play_pause(self) -> None: ...

    def next_track(self) -> None: ...

    def previous_track(self) -> None: ...

    def stop(self) -> None: ...

    def now_playing(self) -> dict[str, Any]: ...


class SystemBackend(Protocol):
    """System telemetry, power, brightness, and app lifecycle interface."""

    def get_stats(self) -> dict[str, Any]: ...

    def lock(self) -> None: ...

    def sleep(self) -> None: ...

    def shutdown(self, delay_s: int = 60) -> None: ...

    def cancel_shutdown(self) -> None: ...

    def get_brightness(self) -> dict[str, Any]: ...

    def set_brightness(self, level: int) -> dict[str, Any]: ...

    def open_app(self, launch: str) -> dict[str, Any]: ...

    def close_app(self, process_name: str) -> dict[str, Any]: ...

    def open_url(self, url: str) -> dict[str, Any]: ...

    def get_active_window(self) -> dict[str, Any]: ...

    def list_windows(self) -> list[dict[str, Any]]: ...

    def focus_window(self, query: str) -> dict[str, Any]: ...

    def get_clipboard(self) -> str: ...

    def set_clipboard(self, text: str) -> None: ...

    def open_whatsapp_chat(self, phone_digits: str, text: str) -> dict[str, Any]: ...

    def send_whatsapp_message(self, phone_digits: str, text: str, keyboard: InputBackend, *, delay_s: float = 2.5) -> dict[str, Any]: ...

    def capture_screen(self, max_width: int = 1280) -> dict[str, Any]: ...
