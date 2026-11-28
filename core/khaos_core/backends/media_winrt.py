"""Windows media transport controls and optional WinRT now-playing metadata."""

from __future__ import annotations

import asyncio
from typing import Any

from pynput.keyboard import Controller as KeyboardController
from pynput.keyboard import Key


class WinRTMediaBackend:
    """Media key playback control with graceful fallback when WinRT is absent."""

    def __init__(self) -> None:
        self._keyboard = KeyboardController()

    def _tap(self, key: Key) -> None:
        self._keyboard.press(key)
        self._keyboard.release(key)

    def play_pause(self) -> None:
        self._tap(Key.media_play_pause)

    def next_track(self) -> None:
        self._tap(Key.media_next)

    def previous_track(self) -> None:
        self._tap(Key.media_previous)

    def stop(self) -> None:
        media_stop = getattr(Key, "media_stop", None)
        if media_stop is None:
            raise RuntimeError("media_stop key is not supported on this platform")
        self._tap(media_stop)

    def now_playing(self) -> dict[str, Any]:
        try:
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as SessionManager,
            )
        except ImportError:
            return {"available": False}

        async def _query() -> dict[str, Any]:
            manager = await SessionManager.request_async()
            session = manager.get_current_session()
            if session is None:
                return {"available": True, "active": False}
            props = await session.try_get_media_properties_async()
            playback = session.get_playback_info()
            status = (
                str(playback.playback_status.name).lower()
                if playback and playback.playback_status is not None
                else "unknown"
            )
            return {
                "available": True,
                "active": True,
                "title": props.title or "",
                "artist": props.artist or "",
                "album": props.album_title or "",
                "app": session.source_app_user_model_id or "",
                "status": status,
            }

        try:
            return asyncio.run(_query())
        except Exception as exc:
            return {"available": False, "error": str(exc)}
