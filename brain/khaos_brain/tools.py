"""Action schema conversion and tool name encoding for LLM tool-calling."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

_GEMINI_ALLOWED_KEYS = {
    "type",
    "description",
    "properties",
    "required",
    "enum",
    "items",
    "minimum",
    "maximum",
    "minItems",
    "maxItems",
    "minLength",
    "maxLength",
    "nullable",
    "format",
}

_OLLAMA_STRIP_KEYS = {"title", "additionalProperties", "$defs"}


@dataclass(frozen=True)
class ToolSpec:
    """Normalized tool specification derived from KhaOS Core action schemas."""

    name_encoded: str
    action_name: str
    description: str
    parameters: dict[str, Any]
    dangerous: bool


def encode_name(action_name: str) -> str:
    """Encode a dotted KhaOS action name (e.g. 'volume.set') into 'volume__set'."""
    return action_name.replace(".", "__")


def decode_name(encoded_name: str) -> str:
    """Decode a tool name (e.g. 'volume__set') back into 'volume.set'."""
    return encoded_name.replace("__", ".")


def strip_confirm(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a deep copy of a JSON schema with the 'confirm' field removed."""
    cleaned = copy.deepcopy(schema)
    props = cleaned.get("properties")
    if isinstance(props, dict):
        props.pop("confirm", None)
    required = cleaned.get("required")
    if isinstance(required, list) and "confirm" in required:
        cleaned["required"] = [item for item in required if item != "confirm"]
    return cleaned


def strip_ollama_metadata(schema: dict[str, Any]) -> dict[str, Any]:
    """Remove Pydantic metadata keys (title, additionalProperties) recursively for Ollama."""
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for key, val in schema.items():
        if key in _OLLAMA_STRIP_KEYS:
            continue
        if key == "properties" and isinstance(val, dict):
            out[key] = {k: strip_ollama_metadata(v) for k, v in val.items()}
        elif key == "items" and isinstance(val, dict):
            out[key] = strip_ollama_metadata(val)
        elif isinstance(val, list):
            out[key] = [strip_ollama_metadata(item) if isinstance(item, dict) else item for item in val]
        else:
            out[key] = copy.deepcopy(val)
    return out


def sanitize_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Sanitize a JSON schema recursively for Gemini FunctionDeclaration parameters."""
    if not isinstance(schema, dict):
        return {}

    node = copy.deepcopy(schema)
    any_of = node.pop("anyOf", None)
    if isinstance(any_of, list):
        non_null = [
            item for item in any_of if isinstance(item, dict) and item.get("type") != "null"
        ]
        has_null = any(isinstance(item, dict) and item.get("type") == "null" for item in any_of)
        if len(non_null) == 1:
            merged = dict(non_null[0])
            if "description" in node and "description" not in merged:
                merged["description"] = node["description"]
            if has_null:
                merged["nullable"] = True
            node = merged

    result: dict[str, Any] = {}
    for key, val in node.items():
        if key not in _GEMINI_ALLOWED_KEYS:
            continue
        if key == "properties" and isinstance(val, dict):
            result["properties"] = {prop: sanitize_schema(sub) for prop, sub in val.items()}
        elif key == "items" and isinstance(val, dict):
            result["items"] = sanitize_schema(val)
        else:
            result[key] = val

    return result


def build_tool_specs(schemas: list[dict[str, Any]]) -> list[ToolSpec]:
    """Convert KhaOS Core /actions schema entries into ToolSpec objects."""
    specs: list[ToolSpec] = []
    for entry in schemas:
        action_name = str(entry["name"])
        description = str(entry.get("description", ""))
        dangerous = bool(entry.get("dangerous", False))
        if dangerous:
            description = f"{description} (Tehlikeli: kullanıcı onayı Brain tarafından alınır.)"
        raw_params = entry.get("params_schema") or {"type": "object", "properties": {}}
        params = strip_confirm(raw_params)
        specs.append(
            ToolSpec(
                name_encoded=encode_name(action_name),
                action_name=action_name,
                description=description,
                parameters=params,
                dangerous=dangerous,
            )
        )
    return specs
