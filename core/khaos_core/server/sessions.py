"""Active WebSocket/UDP session management."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any

from khaos_core.server.protocol import is_seq_newer


@dataclass
class Session:
    """Authenticated client session linked across WebSocket and UDP."""

    session_bytes: bytes
    session_hex: str
    client: str
    version: str
    remote_ip: str = ""
    connected_at: float = field(default_factory=time.time)
    last_move_seq: int | None = None


class SessionStore:
    """In-memory store mapping 8-byte session tokens to active client sessions."""

    def __init__(self) -> None:
        self._sessions: dict[bytes, Session] = {}

    def create(self, client: str, version: str, remote_ip: str = "") -> Session:
        """Allocate a fresh 8-byte random session."""
        raw = os.urandom(8)
        while raw in self._sessions:
            raw = os.urandom(8)
        sess = Session(
            session_bytes=raw,
            session_hex=raw.hex(),
            client=client,
            version=version,
            remote_ip=remote_ip,
        )
        self._sessions[raw] = sess
        return sess

    def list_sessions(self) -> list[dict[str, Any]]:
        """Return active client session metadata for telemetry."""
        return [
            {
                "client": s.client,
                "version": s.version,
                "ip": s.remote_ip,
                "connected_at": s.connected_at,
            }
            for s in self._sessions.values()
        ]

    def get(self, session_bytes: bytes) -> Session | None:
        """Look up an active session by 8-byte key."""
        return self._sessions.get(session_bytes)

    def remove(self, session_bytes: bytes) -> None:
        """Remove a session when its WebSocket connection closes."""
        self._sessions.pop(session_bytes, None)

    def should_accept_move(self, session_bytes: bytes, seq: int) -> bool:
        """Check session validity and sequence freshness for UDP MOVE packets."""
        sess = self._sessions.get(session_bytes)
        if sess is None:
            return False
        if not is_seq_newer(seq, sess.last_move_seq):
            return False
        sess.last_move_seq = seq
        return True

    def __len__(self) -> int:
        return len(self._sessions)
