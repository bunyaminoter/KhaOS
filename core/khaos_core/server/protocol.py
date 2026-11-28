"""WebSocket JSON schemas and UDP binary packet codec."""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, Field, TypeAdapter, ValidationError

# ---------------------------------------------------------------------------
# WebSocket JSON Protocol Models
# ---------------------------------------------------------------------------


class HelloMessage(BaseModel):
    """Mandatory initial authentication handshake message."""

    type: Literal["hello"]
    token: str
    client: str = "unknown"
    version: str = "0.1.0"


class ActionMessage(BaseModel):
    """Execute a registered action."""

    type: Literal["action"]
    id: str
    name: str
    params: dict[str, Any] = Field(default_factory=dict)


class ListActionsMessage(BaseModel):
    """Request JSON schemas for all registered actions."""

    type: Literal["list_actions"]


class PingMessage(BaseModel):
    """Keepalive ping message."""

    type: Literal["ping"]


ClientWsMessage = Annotated[
    Union[HelloMessage, ActionMessage, ListActionsMessage, PingMessage],
    Field(discriminator="type"),
]
_WS_ADAPTER: TypeAdapter[ClientWsMessage] = TypeAdapter(ClientWsMessage)


def parse_ws_message(raw_text: str) -> tuple[dict[str, Any] | None, ClientWsMessage | None, str | None]:
    """Parse raw WebSocket text into a validated message or error description.

    Returns (raw_dict, parsed_message, error_message).
    """
    try:
        raw_obj = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        return None, None, f"Invalid JSON: {exc}"

    if not isinstance(raw_obj, dict):
        return None, None, "Message must be a JSON object"

    try:
        parsed = _WS_ADAPTER.validate_python(raw_obj)
    except ValidationError as exc:
        return raw_obj, None, str(exc)

    return raw_obj, parsed, None


# ---------------------------------------------------------------------------
# UDP Binary Protocol Codec (Little-Endian)
# ---------------------------------------------------------------------------

UDP_MAGIC = b"KH"
UDP_VERSION = 1

UDP_TYPE_MOVE = 0x01
UDP_TYPE_SCROLL = 0x02
UDP_TYPE_BUTTON = 0x03

UDP_HEADER_STRUCT = struct.Struct("<2sBB8sH")  # magic, version, type, session(8B), seq(u16)
UDP_MOVE_STRUCT = struct.Struct("<hh")        # dx, dy
UDP_SCROLL_STRUCT = struct.Struct("<hh")      # dx, dy
UDP_BUTTON_STRUCT = struct.Struct("<BB")      # button, state

BUTTON_NAMES: dict[int, str] = {
    0: "left",
    1: "right",
    2: "middle",
}

BUTTON_STATES: dict[int, str] = {
    0: "up",
    1: "down",
    2: "click",
    3: "double",
}


@dataclass(frozen=True)
class UdpMovePacket:
    """Decoded relative mouse movement packet."""

    session: bytes
    seq: int
    dx: int
    dy: int


@dataclass(frozen=True)
class UdpScrollPacket:
    """Decoded mouse scroll packet."""

    session: bytes
    seq: int
    dx: int
    dy: int


@dataclass(frozen=True)
class UdpButtonPacket:
    """Decoded mouse button event packet."""

    session: bytes
    seq: int
    button: int
    state: int
    button_name: str
    state_name: str


UdpPacket = Union[UdpMovePacket, UdpScrollPacket, UdpButtonPacket]


def _pack_header(pkt_type: int, session: bytes, seq: int) -> bytes:
    if len(session) != 8:
        raise ValueError("UDP session token must be exactly 8 bytes")
    return UDP_HEADER_STRUCT.pack(UDP_MAGIC, UDP_VERSION, pkt_type, session, seq & 0xFFFF)


def encode_udp_move(session: bytes, seq: int, dx: int, dy: int) -> bytes:
    """Encode a 0x01 MOVE UDP packet."""
    return _pack_header(UDP_TYPE_MOVE, session, seq) + UDP_MOVE_STRUCT.pack(dx, dy)


def encode_udp_scroll(session: bytes, seq: int, dx: int, dy: int) -> bytes:
    """Encode a 0x02 SCROLL UDP packet."""
    return _pack_header(UDP_TYPE_SCROLL, session, seq) + UDP_SCROLL_STRUCT.pack(dx, dy)


def encode_udp_button(session: bytes, seq: int, button: int, state: int) -> bytes:
    """Encode a 0x03 BUTTON UDP packet."""
    if button not in BUTTON_NAMES:
        raise ValueError(f"Invalid button code: {button}")
    if state not in BUTTON_STATES:
        raise ValueError(f"Invalid button state code: {state}")
    return _pack_header(UDP_TYPE_BUTTON, session, seq) + UDP_BUTTON_STRUCT.pack(button, state)


def decode_udp_packet(data: bytes) -> UdpPacket | None:
    """Decode raw UDP datagram, returning None if malformed or unknown."""
    if len(data) < UDP_HEADER_STRUCT.size:
        return None

    magic, version, pkt_type, session, seq = UDP_HEADER_STRUCT.unpack_from(data, 0)
    if magic != UDP_MAGIC or version != UDP_VERSION:
        return None

    payload = data[UDP_HEADER_STRUCT.size :]

    if pkt_type == UDP_TYPE_MOVE:
        if len(payload) != UDP_MOVE_STRUCT.size:
            return None
        dx, dy = UDP_MOVE_STRUCT.unpack(payload)
        return UdpMovePacket(session=session, seq=seq, dx=dx, dy=dy)

    if pkt_type == UDP_TYPE_SCROLL:
        if len(payload) != UDP_SCROLL_STRUCT.size:
            return None
        dx, dy = UDP_SCROLL_STRUCT.unpack(payload)
        return UdpScrollPacket(session=session, seq=seq, dx=dx, dy=dy)

    if pkt_type == UDP_TYPE_BUTTON:
        if len(payload) != UDP_BUTTON_STRUCT.size:
            return None
        button, state = UDP_BUTTON_STRUCT.unpack(payload)
        button_name = BUTTON_NAMES.get(button)
        state_name = BUTTON_STATES.get(state)
        if button_name is None or state_name is None:
            return None
        return UdpButtonPacket(
            session=session,
            seq=seq,
            button=button,
            state=state,
            button_name=button_name,
            state_name=state_name,
        )

    return None


def is_seq_newer(seq: int, last_seq: int | None) -> bool:
    """Compare 16-bit sequence numbers with wrap-around awareness."""
    if last_seq is None:
        return True
    diff = (seq - last_seq) & 0xFFFF
    return 0 < diff < 0x8000
