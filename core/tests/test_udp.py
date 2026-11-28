"""Tests for UDP datagram processing, session validation, and stale sequence drop."""

from __future__ import annotations

import asyncio

from khaos_core.backends.fake import FakeInputBackend
from khaos_core.server.protocol import (
    encode_udp_button,
    encode_udp_move,
    encode_udp_scroll,
)
from khaos_core.server.sessions import SessionStore
from khaos_core.server.udp import KhaOSUdpProtocol


def test_udp_protocol_drops_unknown_and_stale_packets() -> None:
    sessions = SessionStore()
    fake_input = FakeInputBackend()
    proto = KhaOSUdpProtocol(sessions, fake_input)

    # Unknown session is dropped silently
    proto.datagram_received(encode_udp_move(b"\x00" * 8, 1, 10, 10), ("127.0.0.1", 50000))
    assert fake_input.calls == []

    sess = sessions.create("pulse-android", "0.1.0")
    sid = sess.session_bytes

    # Malformed packet dropped silently
    proto.datagram_received(b"bad", ("127.0.0.1", 50000))
    assert fake_input.calls == []

    # Seq 10 accepted
    proto.datagram_received(encode_udp_move(sid, 10, 5, -3), ("127.0.0.1", 50000))
    # Duplicate seq 10 and stale seq 9 dropped
    proto.datagram_received(encode_udp_move(sid, 10, 99, 99), ("127.0.0.1", 50000))
    proto.datagram_received(encode_udp_move(sid, 9, 99, 99), ("127.0.0.1", 50000))
    # Advance near 16-bit boundary (steps < 32768) then test 65535 -> 0 wrap-around
    proto.datagram_received(encode_udp_move(sid, 32000, 1, 0), ("127.0.0.1", 50000))
    proto.datagram_received(encode_udp_move(sid, 64000, 2, 0), ("127.0.0.1", 50000))
    proto.datagram_received(encode_udp_move(sid, 65535, 1, 1), ("127.0.0.1", 50000))
    proto.datagram_received(encode_udp_move(sid, 0, 2, 3), ("127.0.0.1", 50000))
    proto.datagram_received(encode_udp_move(sid, 65535, 99, 99), ("127.0.0.1", 50000))

    # Scroll & button dispatched
    proto.datagram_received(encode_udp_scroll(sid, 1, 0, -2), ("127.0.0.1", 50000))
    proto.datagram_received(encode_udp_button(sid, 2, 0, 2), ("127.0.0.1", 50000))

    assert fake_input.calls == [
        ("move", (5, -3)),
        ("move", (1, 0)),
        ("move", (2, 0)),
        ("move", (1, 1)),
        ("move", (2, 3)),
        ("scroll", (0, -2)),
        ("mouse_button", ("left", "click")),
    ]


async def test_udp_endpoint_live_loopback() -> None:
    sessions = SessionStore()
    fake_input = FakeInputBackend()
    sess = sessions.create("test", "0.1.0")

    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(
        lambda: KhaOSUdpProtocol(sessions, fake_input),
        local_addr=("127.0.0.1", 0),
    )
    try:
        port = transport.get_extra_info("sockname")[1]
        client_transport, _ = await loop.create_datagram_endpoint(
            asyncio.DatagramProtocol,
            remote_addr=("127.0.0.1", port),
        )
        try:
            client_transport.sendto(encode_udp_move(sess.session_bytes, 1, 7, -4))
            await asyncio.sleep(0.05)
        finally:
            client_transport.close()
    finally:
        transport.close()

    assert fake_input.calls == [("move", (7, -4))]
