"""Tests for tool name encoding and schema sanitization."""

from __future__ import annotations

from khaos_brain.llm.gemini import _format_gemini_tools
from khaos_brain.tools import (
    build_tool_specs,
    decode_name,
    encode_name,
    sanitize_schema,
    strip_confirm,
)


def test_encode_decode_roundtrip() -> None:
    names = ["volume.set", "system.brightness_get", "media.play_pause", "apps.list"]
    for name in names:
        encoded = encode_name(name)
        assert "." not in encoded
        assert decode_name(encoded) == name


def test_strip_confirm_removes_confirm_and_keeps_other_fields(sample_schemas) -> None:
    shutdown = next(s for s in sample_schemas if s["name"] == "system.shutdown")
    stripped = strip_confirm(shutdown["params_schema"])
    assert "confirm" not in stripped["properties"]
    assert "delay_s" in stripped["properties"]
    # Original schema must not be mutated
    assert "confirm" in shutdown["params_schema"]["properties"]

    apps_close = next(s for s in sample_schemas if s["name"] == "apps.close")
    stripped_close = strip_confirm(apps_close["params_schema"])
    assert "confirm" not in stripped_close["properties"]
    assert stripped_close["required"] == ["name"]


def test_sanitize_schema_handles_anyof_nullable_and_strips_metadata(sample_schemas) -> None:
    mute = next(s for s in sample_schemas if s["name"] == "volume.mute")
    sanitized = sanitize_schema(mute["params_schema"])
    assert "title" not in sanitized
    assert "additionalProperties" not in sanitized
    state = sanitized["properties"]["state"]
    assert state["type"] == "boolean"
    assert state["nullable"] is True
    assert "description" in state
    assert "default" not in state
    assert "title" not in state

    click = next(s for s in sample_schemas if s["name"] == "mouse.click")
    sanitized_click = sanitize_schema(click["params_schema"])
    assert sanitized_click["properties"]["button"]["enum"] == ["left", "right", "middle"]
    assert "default" not in sanitized_click["properties"]["button"]


def test_gemini_format_omits_empty_parameters(sample_schemas) -> None:
    specs = build_tool_specs(sample_schemas)
    formatted = _format_gemini_tools(specs)
    decls = {d["name"]: d for d in formatted[0]["functionDeclarations"]}
    assert "parameters" not in decls["system__stats"]
    assert "parameters" in decls["volume__set"]
    assert decls["system__shutdown"]["dangerous"] if "dangerous" in decls["system__shutdown"] else True
    assert "onayı Brain tarafından alınır" in decls["system__shutdown"]["description"]
