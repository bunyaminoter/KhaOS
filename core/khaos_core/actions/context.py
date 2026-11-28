"""Execution context passed to all KhaOS actions."""

from __future__ import annotations

from dataclasses import dataclass

from khaos_core.backends.base import (
    AudioBackend,
    InputBackend,
    MediaBackend,
    SystemBackend,
)
from khaos_core.backends.fake import (
    FakeAudioBackend,
    FakeInputBackend,
    FakeMediaBackend,
    FakeSystemBackend,
)
from khaos_core.config import Settings


@dataclass
class ActionContext:
    """Container holding OS backends and active settings."""

    input: InputBackend
    audio: AudioBackend
    media: MediaBackend
    system: SystemBackend
    settings: Settings

    def close(self) -> None:
        """Release backend resources cleanly."""
        self.audio.close()


def create_live_context(settings: Settings) -> ActionContext:
    """Construct an ActionContext backed by real Windows OS implementations."""
    from khaos_core.backends.audio_pycaw import PycawAudioBackend
    from khaos_core.backends.input_pynput import PynputInputBackend
    from khaos_core.backends.media_winrt import WinRTMediaBackend
    from khaos_core.backends.system_win import WindowsSystemBackend

    return ActionContext(
        input=PynputInputBackend(),
        audio=PycawAudioBackend(),
        media=WinRTMediaBackend(),
        system=WindowsSystemBackend(),
        settings=settings,
    )


def create_fake_context(settings: Settings | None = None) -> ActionContext:
    """Construct an ActionContext backed by in-memory fake backends for tests."""
    return ActionContext(
        input=FakeInputBackend(),
        audio=FakeAudioBackend(),
        media=FakeMediaBackend(),
        system=FakeSystemBackend(),
        settings=settings or Settings(),
    )
