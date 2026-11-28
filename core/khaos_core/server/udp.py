"""AsyncIO UDP datagram server for low-latency mouse control."""

from __future__ import annotations

import asyncio
import logging

from khaos_core.backends.base import InputBackend
from khaos_core.server.protocol import (
    UdpButtonPacket,
    UdpMovePacket,
    UdpScrollPacket,
    decode_udp_packet,
)
from khaos_core.server.sessions import SessionStore

logger = logging.getLogger(__name__)


class KhaOSUdpProtocol(asyncio.DatagramProtocol):
    """Handle incoming KH binary UDP packets for authenticated sessions."""

    def __init__(self, sessions: SessionStore, input_backend: InputBackend) -> None:
        self._sessions = sessions
        self._input = input_backend

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        pkt = decode_udp_packet(data)
        if pkt is None:
            logger.debug("Dropped malformed UDP packet (%d bytes) from %s", len(data), addr)
            return

        if self._sessions.get(pkt.session) is None:
            logger.debug("Dropped UDP packet for unknown session from %s", addr)
            return

        try:
            if isinstance(pkt, UdpMovePacket):
                if not self._sessions.should_accept_move(pkt.session, pkt.seq):
                    logger.debug("Dropped stale UDP MOVE seq=%d", pkt.seq)
                    return
                self._input.move(pkt.dx, pkt.dy)
            elif isinstance(pkt, UdpScrollPacket):
                self._input.scroll(pkt.dx, pkt.dy)
            elif isinstance(pkt, UdpButtonPacket):
                self._input.mouse_button(pkt.button_name, pkt.state_name)
        except Exception:
            logger.exception("Error processing UDP packet %s", type(pkt).__name__)
