"""Async microphone capture stream using sounddevice."""

from __future__ import annotations

import asyncio
from typing import Any

import numpy as np


class MicStream:
    """Async stream yielding 16 kHz mono int16 microphone frames."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        frame_samples: int = 1280,
        device: int | str | None = None,
        max_queue: int = 200,
    ) -> None:
        self.sample_rate = sample_rate
        self.frame_samples = frame_samples
        self.device = device
        self._max_queue = max_queue
        self._queue: asyncio.Queue[np.ndarray] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stream: Any = None

    def _enqueue(self, frame: np.ndarray) -> None:
        if self._queue is None:
            return
        if self._queue.full():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        self._queue.put_nowait(frame)

    def _callback(self, indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
        if self._loop is None:
            return
        frame = indata.copy().ravel()
        self._loop.call_soon_threadsafe(self._enqueue, frame)

    def start(self) -> None:
        """Open and start the sounddevice InputStream."""
        if self._stream is not None:
            return
        import sounddevice as sd

        self._loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue(maxsize=self._max_queue)
        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="int16",
            blocksize=self.frame_samples,
            device=self.device,
            callback=self._callback,
        )
        self._stream.start()

    def stop(self) -> None:
        """Stop and close the microphone stream."""
        if self._stream is not None:
            try:
                self._stream.stop()
            finally:
                self._stream.close()
                self._stream = None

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
