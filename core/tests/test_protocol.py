"""Tests for WebSocket message parsing and UDP binary protocol codec."""

from __future__ import annotations

import ctypes
import struct
import sys

import pytest

from khaos_core.server.protocol import (
    ActionMessage,
    HelloMessage,
    ListActionsMessage,
    PingMessage,
    UdpButtonPacket,
    UdpMovePacket,
    UdpScrollPacket,
    decode_udp_packet,
    encode_udp_button,
    encode_udp_move,
    encode_udp_scroll,
    is_seq_newer,
    parse_ws_message,
)


def test_ws_message_parsing() -> None:
    _, msg, err = parse_ws_message('{"type":"hello","token":"abc","client":"cli"}')
    assert err is None and isinstance(msg, HelloMessage)

    _, msg, err = parse_ws_message('{"type":"action","id":"1","name":"volume.get"}')
    assert err is None and isinstance(msg, ActionMessage) and msg.params == {}

    _, msg, err = parse_ws_message('{"type":"list_actions"}')
    assert err is None and isinstance(msg, ListActionsMessage)

    _, msg, err = parse_ws_message('{"type":"ping"}')
    assert err is None and isinstance(msg, PingMessage)

    _, bad, err = parse_ws_message("{not json")
    assert bad is None and err is not None

    _, unknown, err = parse_ws_message('{"type":"bogus"}')
    assert unknown is None and err is not None


def test_udp_roundtrip() -> None:
    session = b"\x01\x02\x03\x04\x05\x06\x07\x08"

    raw_move = encode_udp_move(session, seq=42, dx=-120, dy=350)
    pkt_move = decode_udp_packet(raw_move)
    assert pkt_move == UdpMovePacket(session=session, seq=42, dx=-120, dy=350)

    raw_scroll = encode_udp_scroll(session, seq=43, dx=2, dy=-5)
    pkt_scroll = decode_udp_packet(raw_scroll)
    assert pkt_scroll == UdpScrollPacket(session=session, seq=43, dx=2, dy=-5)

    raw_btn = encode_udp_button(session, seq=44, button=1, state=3)
    pkt_btn = decode_udp_packet(raw_btn)
    assert pkt_btn == UdpButtonPacket(
        session=session,
        seq=44,
        button=1,
        state=3,
        button_name="right",
        state_name="double",
    )


def test_udp_rejects_malformed_packets() -> None:
    session = b"\x11" * 8
    assert decode_udp_packet(b"short") is None

    bad_magic = struct.pack("<2sBB8sHhh", b"XX", 1, 1, session, 1, 5, 5)
    assert decode_udp_packet(bad_magic) is None

    bad_version = struct.pack("<2sBB8sHhh", b"KH", 2, 1, session, 1, 5, 5)
    assert decode_udp_packet(bad_version) is None

    bad_type = struct.pack("<2sBB8sHhh", b"KH", 1, 99, session, 1, 5, 5)
    assert decode_udp_packet(bad_type) is None

    truncated_move = encode_udp_move(session, 1, 10, 20)[:-1]
    assert decode_udp_packet(truncated_move) is None

    bad_button = struct.pack("<2sBB8sHBB", b"KH", 1, 3, session, 1, 9, 2)
    assert decode_udp_packet(bad_button) is None


def test_seq_wrap_around() -> None:
    assert is_seq_newer(0, None)
    assert is_seq_newer(1, 0)
    assert not is_seq_newer(1, 1)
    assert not is_seq_newer(0, 1)
    # Wrap-around 65535 -> 0 -> 1
    assert is_seq_newer(0, 65535)
    assert is_seq_newer(2, 65534)
    # Stale packet from before wrap-around
    assert not is_seq_newer(65535, 0)
    assert not is_seq_newer(65530, 5)


@pytest.mark.skipif(
    sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8,
    reason="64-bit Windows SendInput struct size check",
)
def test_win32_input_struct_size() -> None:
    from khaos_core.backends.input_pynput import INPUT

    assert ctypes.sizeof(INPUT) == 40
