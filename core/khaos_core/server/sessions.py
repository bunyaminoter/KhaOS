"""Active WebSocket/UDP session management."""

from __future__ import annotations

import os
from dataclasses import dataclass

from khaos_core.server.protocol import is_seq_newer


@dataclass
class Session:
    """Authenticated client session linked across WebSocket and UDP."""

    session_bytes: bytes
    session_hex: str
    client: str
    version: str
    last_move_seq: int | None = None


class SessionStore:
    """In-memory store mapping 8-byte session tokens to active client sessions."""

    def __init__(self) -> None:
        self._sessions: dict[bytes, Session] = {}

    def create(self, client: str, version: str) -> Session:
        """Allocate a fresh 8-byte random session."""
        raw = os.urandom(8)
        while raw in self._sessions:
            raw = os.urandom(8)
        sess = Session(
            session_bytes=raw,
            session_hex=raw.hex(),
            client=client,
            version=version,
        )
        self._sessions[raw] = sess
        return sess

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
