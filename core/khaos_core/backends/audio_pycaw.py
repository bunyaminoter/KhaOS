"""Windows master audio backend using pycaw on a dedicated COM thread."""

from __future__ import annotations

import ctypes
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import comtypes
from comtypes import CLSCTX_ALL
from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume


class PycawAudioBackend:
    """Thread-safe Windows master volume controller via single-worker COM executor."""

    def __init__(self) -> None:
        self._executor = ThreadPoolExecutor(
            max_workers=1,
            initializer=comtypes.CoInitialize,
            thread_name_prefix="khaos-pycaw",
        )

    def _get_endpoint_volume(self) -> Any:
        devices = AudioUtilities.GetSpeakers()
        if hasattr(devices, "EndpointVolume"):
            return devices.EndpointVolume
        interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return ctypes.cast(interface, ctypes.POINTER(IAudioEndpointVolume))

    def _read_state(self, endpoint: Any) -> dict[str, Any]:
        scalar = float(endpoint.GetMasterVolumeLevelScalar())
        muted = bool(endpoint.GetMute())
        return {"level": round(scalar * 100), "muted": muted}

    def _get_volume_sync(self) -> dict[str, Any]:
        return self._read_state(self._get_endpoint_volume())

    def _set_volume_sync(self, level: int) -> dict[str, Any]:
        clamped = max(0, min(100, int(level)))
        endpoint = self._get_endpoint_volume()
        endpoint.SetMasterVolumeLevelScalar(clamped / 100.0, None)
        return self._read_state(endpoint)

    def _set_mute_sync(self, state: bool | None) -> dict[str, Any]:
        endpoint = self._get_endpoint_volume()
        target = (not bool(endpoint.GetMute())) if state is None else bool(state)
        endpoint.SetMute(int(target), None)
        return self._read_state(endpoint)

    def get_volume(self) -> dict[str, Any]:
        return self._executor.submit(self._get_volume_sync).result(timeout=5.0)

    def set_volume(self, level: int) -> dict[str, Any]:
        return self._executor.submit(self._set_volume_sync, level).result(timeout=5.0)

    def set_mute(self, state: bool | None) -> dict[str, Any]:
        return self._executor.submit(self._set_mute_sync, state).result(timeout=5.0)

    def close(self) -> None:
        self._executor.shutdown(wait=False)
