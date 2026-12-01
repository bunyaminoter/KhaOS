"""Async microphone capture stream with automatic Windows audio hotplug recovery."""

from __future__ import annotations

import asyncio
import ctypes
import logging
import sys
import time
from ctypes import wintypes
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)


def get_audio_topology_signature() -> tuple[str, str, str, str, int] | None:
    """Query Windows MMDeviceAPI default capture/render IDs and active endpoint count.

    Returns None on non-Windows platforms or if COM enumeration is unavailable.
    """
    if sys.platform != "win32":
        return None

    try:
        ole32 = ctypes.windll.ole32

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        clsid_enumerator = _GUID(
            0xBCDE0395,
            0xE52F,
            0x467C,
            (ctypes.c_ubyte * 8)(0x8E, 0x3D, 0xC4, 0x57, 0x92, 0x91, 0x69, 0x2E),
        )
        iid_enumerator = _GUID(
            0xA95664D2,
            0x9614,
            0x4F35,
            (ctypes.c_ubyte * 8)(0xA7, 0x46, 0xDE, 0x8D, 0xB6, 0x36, 0x17, 0xE6),
        )

        hr_init = ole32.CoInitializeEx(None, 0)
        should_uninit = hr_init in (0, 1)  # S_OK or S_FALSE
        try:
            enum_ptr = ctypes.c_void_p()
            hr = ole32.CoCreateInstance(
                ctypes.byref(clsid_enumerator),
                None,
                1,  # CLSCTX_INPROC_SERVER
                ctypes.byref(iid_enumerator),
                ctypes.byref(enum_ptr),
            )
            if hr != 0 or not enum_ptr.value:
                return None

            vtbl = ctypes.cast(
                ctypes.cast(enum_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
                ctypes.POINTER(ctypes.c_void_p),
            )
            release_enum = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
            enum_endpoints = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.c_int,
                wintypes.DWORD,
                ctypes.POINTER(ctypes.c_void_p),
            )(vtbl[3])
            get_default = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.POINTER(ctypes.c_void_p),
            )(vtbl[4])

            def _default_id(data_flow: int, role: int) -> str:
                dev_ptr = ctypes.c_void_p()
                if get_default(enum_ptr, data_flow, role, ctypes.byref(dev_ptr)) != 0 or not dev_ptr.value:
                    return ""
                dev_vtbl = ctypes.cast(
                    ctypes.cast(dev_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
                    ctypes.POINTER(ctypes.c_void_p),
                )
                dev_release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(dev_vtbl[2])
                dev_get_id = ctypes.WINFUNCTYPE(
                    ctypes.c_long,
                    ctypes.c_void_p,
                    ctypes.POINTER(wintypes.LPWSTR),
                )(dev_vtbl[5])
                pwstr = wintypes.LPWSTR()
                try:
                    if dev_get_id(dev_ptr, ctypes.byref(pwstr)) == 0 and pwstr.value:
                        val = str(pwstr.value)
                        ole32.CoTaskMemFree(pwstr)
                        return val
                    return ""
                finally:
                    dev_release(dev_ptr)

            def _active_count() -> int:
                coll_ptr = ctypes.c_void_p()
                # eAll = 2, DEVICE_STATE_ACTIVE = 0x1
                if enum_endpoints(enum_ptr, 2, 1, ctypes.byref(coll_ptr)) != 0 or not coll_ptr.value:
                    return 0
                coll_vtbl = ctypes.cast(
                    ctypes.cast(coll_ptr, ctypes.POINTER(ctypes.c_void_p))[0],
                    ctypes.POINTER(ctypes.c_void_p),
                )
                coll_release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(coll_vtbl[2])
                coll_get_count = ctypes.WINFUNCTYPE(
                    ctypes.c_long,
                    ctypes.c_void_p,
                    ctypes.POINTER(wintypes.UINT),
                )(coll_vtbl[3])
                cnt = wintypes.UINT(0)
                try:
                    if coll_get_count(coll_ptr, ctypes.byref(cnt)) == 0:
                        return int(cnt.value)
                    return 0
                finally:
                    coll_release(coll_ptr)

            try:
                # data_flow: eRender=0, eCapture=1 | role: eConsole=0, eCommunications=2
                cap_console = _default_id(1, 0)
                cap_comm = _default_id(1, 2)
                ren_console = _default_id(0, 0)
                ren_comm = _default_id(0, 2)
                active_cnt = _active_count()
                return (cap_console, cap_comm, ren_console, ren_comm, active_cnt)
            finally:
                release_enum(enum_ptr)
        finally:
            if should_uninit:
                ole32.CoUninitialize()
    except Exception:
        return None


class MicStream:
    """Async stream yielding 16 kHz mono int16 microphone frames with hotplug recovery."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        frame_samples: int = 1280,
        device: int | str | None = None,
        max_queue: int = 200,
        topology_fn: Any = get_audio_topology_signature,
    ) -> None:
        self.sample_rate = sample_rate
        self.frame_samples = frame_samples
        self.device = device
        self._max_queue = max_queue
        self._topology_fn = topology_fn
        self._queue: asyncio.Queue[np.ndarray] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stream: Any = None
        self._aborted = False
        self._last_frame_at = 0.0
        self._zero_run_frames = 0
        self._zero_reopen_cooldown_until = 0.0
        self._topology_sig: Any = None
        self._last_topology_check_at = 0.0

    def _enqueue(self, frame: np.ndarray, is_all_zero: bool) -> None:
        if self._queue is None:
            return
        self._last_frame_at = time.monotonic()
        if is_all_zero:
            self._zero_run_frames += 1
        else:
            self._zero_run_frames = 0
        if self._queue.full():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        self._queue.put_nowait(frame)

    def _on_finished(self) -> None:
        self._aborted = True

    def _callback(self, indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
        if self._loop is None:
            return
        frame = indata.copy().ravel()
        is_all_zero = bool(frame.size > 0 and not np.any(frame))
        try:
            self._loop.call_soon_threadsafe(self._enqueue, frame, is_all_zero)
        except RuntimeError:
            pass

    def _open_input_stream(self, sd: Any, target_device: int | str | None) -> Any:
        stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="int16",
            blocksize=self.frame_samples,
            device=target_device,
            callback=self._callback,
            finished_callback=self._on_finished,
        )
        stream.start()
        return stream

    def _log_active_device(self, sd: Any, prefix: str) -> None:
        try:
            dev_idx = self._stream.device if self._stream is not None else self.device
            info = sd.query_devices(dev_idx, "input")
            dev_name = info.get("name", str(dev_idx)) if isinstance(info, dict) else str(dev_idx)
            logger.info("%s: %s", prefix, dev_name)
        except Exception:
            logger.info("%s (device=%r)", prefix, self.device)

    def start(self) -> None:
        """Open and start the sounddevice InputStream."""
        if self._stream is not None:
            return
        import sounddevice as sd

        self._loop = asyncio.get_running_loop()
        if self._queue is None:
            self._queue = asyncio.Queue(maxsize=self._max_queue)
        now = time.monotonic()
        self._aborted = False
        self._last_frame_at = now
        self._zero_run_frames = 0
        self._topology_sig = self._topology_fn()
        self._last_topology_check_at = now
        try:
            self._stream = self._open_input_stream(sd, self.device)
        except Exception:
            if self.device is None:
                raise
            logger.warning(
                "Seçili mikrofon açılamadı (%r); varsayılan giriş cihazına geçiliyor.",
                self.device,
            )
            self._stream = self._open_input_stream(sd, None)
        self._log_active_device(sd, "Mikrofon akışı başlatıldı")

    def _close_stream_only(self) -> None:
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

    def stop(self) -> None:
        """Stop and close the microphone stream."""
        self._close_stream_only()

    def needs_reopen(
        self,
        *,
        now: float | None = None,
        stall_timeout_s: float = 1.2,
        topology_interval_s: float = 1.5,
    ) -> str | None:
        """Return a reason string if the underlying audio stream died or devices changed."""
        ts = time.monotonic() if now is None else now
        if self._stream is None or self._aborted:
            return "stream_aborted"
        if not bool(getattr(self._stream, "active", True)):
            return "stream_inactive"
        if self._last_frame_at > 0.0 and (ts - self._last_frame_at) >= stall_timeout_s:
            return "frame_stall"
        if self._zero_run_frames >= 35 and ts >= self._zero_reopen_cooldown_until:
            self._zero_reopen_cooldown_until = ts + 10.0
            return "zero_signal_stall"
        if (ts - self._last_topology_check_at) >= topology_interval_s:
            self._last_topology_check_at = ts
            current_sig = self._topology_fn()
            if current_sig is not None:
                if self._topology_sig is not None and current_sig != self._topology_sig:
                    self._topology_sig = current_sig
                    return "device_changed"
                self._topology_sig = current_sig
        return None

    def reopen(self, *, retries: int = 4, settle_s: float = 0.25) -> bool:
        """Reinitialize PortAudio and reopen the microphone stream after hotplug/stall."""
        import sounddevice as sd

        self._close_stream_only()
        if settle_s > 0:
            time.sleep(settle_s)

        last_exc: Exception | None = None
        for attempt in range(max(1, retries)):
            try:
                if hasattr(sd, "_terminate") and hasattr(sd, "_initialize"):
                    try:
                        sd._terminate()
                    except Exception:
                        pass
                    sd._initialize()

                try:
                    self._stream = self._open_input_stream(sd, self.device)
                except Exception:
                    if self.device is None:
                        raise
                    self._stream = self._open_input_stream(sd, None)

                now = time.monotonic()
                self._aborted = False
                self._last_frame_at = now
                self._zero_run_frames = 0
                self._topology_sig = self._topology_fn()
                self._last_topology_check_at = now
                self._log_active_device(sd, "Mikrofon akışı yeniden bağlandı")
                return True
            except Exception as exc:
                last_exc = exc
                self._close_stream_only()
                if attempt + 1 < retries:
                    time.sleep(0.35 * (attempt + 1))

        logger.warning("Mikrofon yeniden bağlanamadı: %s", last_exc)
        return False

    async def areopen(self, *, retries: int = 4, settle_s: float = 0.25) -> bool:
        """Asynchronously reinitialize PortAudio and reopen the microphone stream."""
        ok = await asyncio.to_thread(self.reopen, retries=retries, settle_s=settle_s)
        self.drain()
        return ok

    def drain(self) -> None:
        """Discard any buffered frames in the queue."""
        if self._queue is None:
            return
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    async def read(self) -> np.ndarray:
        """Wait for and return the next int16 PCM frame."""
        if self._queue is None:
            raise RuntimeError("MicStream is not started")
        return await self._queue.get()

    async def __aenter__(self) -> MicStream:
        self.start()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()
