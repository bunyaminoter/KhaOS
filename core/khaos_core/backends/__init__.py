"""OS backend implementations for KhaOS Core."""

from khaos_core.backends.base import (
    AudioBackend,
    InputBackend,
    MediaBackend,
    SystemBackend,
    normalize_key_name,
)

__all__ = [
    "AudioBackend",
    "InputBackend",
    "MediaBackend",
    "SystemBackend",
    "normalize_key_name",
]
