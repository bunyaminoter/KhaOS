"""In-memory fake backends for deterministic, side-effect-free unit tests."""

from __future__ import annotations

from typing import Any

from khaos_core.backends.base import normalize_key_name


class FakeInputBackend:
    """Fake mouse and keyboard backend recording all calls."""

    def __init__(self) -> None:
        self.x: int = 100
        self.y: int = 100
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def move(self, dx: int, dy: int) -> tuple[int | None, int | None]:
        self.x += dx
        self.y += dy
        self.calls.append(("move", (dx, dy)))
        return self.x, self.y

    def move_to(self, x: int, y: int) -> tuple[int | None, int | None]:
        self.x = x
        self.y = y
        self.calls.append(("move_to", (x, y)))
        return self.x, self.y

    def click(self, button: str = "left", double: bool = False) -> None:
        if button not in {"left", "right", "middle"}:
            raise ValueError(f"Unknown button: {button}")
        self.calls.append(("click", (button, double)))

    def mouse_button(self, button: str, state: str) -> None:
        self.calls.append(("mouse_button", (button, state)))

    def scroll(self, dx: int, dy: int) -> None:
        self.calls.append(("scroll", (dx, dy)))

    def type_text(self, text: str) -> None:
        self.calls.append(("type_text", (text,)))

    def press(self, key: str) -> None:
        normalize_key_name(key)
        self.calls.append(("press", (key,)))

    def hotkey(self, keys: list[str]) -> None:
        for k in keys:
            normalize_key_name(k)
        self.calls.append(("hotkey", (list(keys),)))


class FakeAudioBackend:
    """Fake audio backend keeping volume and mute state in memory."""

    def __init__(self, level: int = 50, muted: bool = False) -> None:
        self.level = level
        self.muted = muted
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def get_volume(self) -> dict[str, Any]:
        self.calls.append(("get_volume", ()))
        return {"level": self.level, "muted": self.muted}

    def set_volume(self, level: int) -> dict[str, Any]:
        self.level = max(0, min(100, int(level)))
        self.calls.append(("set_volume", (level,)))
        return {"level": self.level, "muted": self.muted}

    def set_mute(self, state: bool | None) -> dict[str, Any]:
        self.muted = (not self.muted) if state is None else bool(state)
        self.calls.append(("set_mute", (state,)))
        return {"level": self.level, "muted": self.muted}

    def close(self) -> None:
        self.calls.append(("close", ()))


class FakeMediaBackend:
    """Fake media backend recording transport commands."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.track: dict[str, Any] = {
            "available": True,
            "active": True,
            "title": "Test Track",
            "artist": "Test Artist",
            "album": "Test Album",
            "app": "Spotify.exe",
            "status": "playing",
        }

    def play_pause(self) -> None:
        self.calls.append("play_pause")

    def next_track(self) -> None:
        self.calls.append("next_track")

    def previous_track(self) -> None:
        self.calls.append("previous_track")

    def stop(self) -> None:
        self.calls.append("stop")

    def now_playing(self) -> dict[str, Any]:
        self.calls.append("now_playing")
        return dict(self.track)


class FakeSystemBackend:
    """Fake system backend for telemetry, power, brightness, and apps."""

    def __init__(self) -> None:
        self.brightness: int = 70
        self.clipboard_text: str = "fake clipboard"
        self.windows: list[dict[str, Any]] = [
            {"title": "Visual Studio Code", "process": "Code.exe", "pid": 4242},
            {"title": "Google Chrome", "process": "chrome.exe", "pid": 5151},
        ]
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def get_stats(self) -> dict[str, Any]:
        self.calls.append(("get_stats", ()))
        return {
            "cpu_percent": 12.5,
            "ram_percent": 45.0,
            "ram_used_gb": 7.2,
            "ram_total_gb": 16.0,
            "battery": {"percent": 88.0, "plugged_in": True, "secs_left": None},
        }

    def lock(self) -> None:
        self.calls.append(("lock", ()))

    def sleep(self) -> None:
        self.calls.append(("sleep", ()))

    def shutdown(self, delay_s: int = 60) -> None:
        self.calls.append(("shutdown", (delay_s,)))

    def cancel_shutdown(self) -> None:
        self.calls.append(("cancel_shutdown", ()))

    def get_brightness(self) -> dict[str, Any]:
        self.calls.append(("get_brightness", ()))
        return {"level": self.brightness, "displays": [self.brightness]}

    def set_brightness(self, level: int) -> dict[str, Any]:
        self.brightness = max(0, min(100, int(level)))
        self.calls.append(("set_brightness", (level,)))
        return {"level": self.brightness, "displays": [self.brightness]}

    def open_app(self, launch: str) -> dict[str, Any]:
        self.calls.append(("open_app", (launch,)))
        return {"launched": launch, "method": "fake"}

    def close_app(self, process_name: str) -> dict[str, Any]:
        self.calls.append(("close_app", (process_name,)))
        return {"process": process_name, "closed_count": 1}

    def open_url(self, url: str) -> dict[str, Any]:
        from urllib.parse import urlparse

        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Only http/https URLs are allowed: {url!r}")
        self.calls.append(("open_url", (url,)))
        return {"opened": url, "method": "fake"}

    def get_active_window(self) -> dict[str, Any]:
        self.calls.append(("get_active_window", ()))
        return dict(self.windows[0])

    def list_windows(self) -> list[dict[str, Any]]:
        self.calls.append(("list_windows", ()))
        return [dict(w) for w in self.windows]

    def focus_window(self, query: str) -> dict[str, Any]:
        needle = query.strip().lower()
        if not needle:
            raise ValueError("Window query cannot be empty")
        for win in self.windows:
            if needle in win["title"].lower() or needle in win["process"].lower():
                self.calls.append(("focus_window", (query,)))
                return {"focused": True, **win}
        raise ValueError(f"No matching window for {query!r}")

    def get_clipboard(self) -> str:
        self.calls.append(("get_clipboard", ()))
        return self.clipboard_text

    def set_clipboard(self, text: str) -> None:
        self.clipboard_text = text
        self.calls.append(("set_clipboard", (text,)))

    def open_whatsapp_chat(self, phone_digits: str, text: str) -> dict[str, Any]:
        self.calls.append(("open_whatsapp_chat", (phone_digits, text)))
        return {"uri": f"whatsapp://send?phone={phone_digits}", "phone": phone_digits, "method": "fake"}

    def send_whatsapp_message(self, phone_digits: str, text: str, keyboard: Any, *, delay_s: float = 2.5) -> dict[str, Any]:
        self.calls.append(("send_whatsapp_message", (phone_digits, text)))
        return {"phone": phone_digits, "sent": True, "verified": True, "method": "fake"}

    def capture_screen(self, max_width: int = 1280) -> dict[str, Any]:
        self.calls.append(("capture_screen", (max_width,)))
        # Minimal valid 1x1 RGB PNG base64
        tiny_png_b64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR42mP8z8AAAAMBAQEAY3Y2AAAAAElFTkSuQmCC"
        return {
            "mime_type": "image/png",
            "width": 1,
            "height": 1,
            "image_b64": tiny_png_b64,
        }
