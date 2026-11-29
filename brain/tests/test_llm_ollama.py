"""Tests for OllamaProvider using httpx.MockTransport."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from khaos_brain.llm.base import LLMError, LLMUnavailableError
from khaos_brain.llm.ollama import OllamaProvider
from khaos_brain.tools import build_tool_specs


async def test_ollama_tool_calling_and_string_args(sample_schemas) -> None:
    seen_requests: list[dict[str, Any]] = []
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        assert request.url.path == "/api/chat"
        body = json.loads(request.content.decode("utf-8"))
        seen_requests.append(body)

        if call_count == 1:
            return httpx.Response(
                200,
                json={
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "volume__set",
                                    "arguments": '{"level": 45}',
                                }
                            }
                        ],
                    }
                },
            )
        return httpx.Response(
            200,
            json={"message": {"role": "assistant", "content": "Ses 45 oldu."}},
        )

    provider = OllamaProvider(
        model="qwen2.5:7b",
        transport=httpx.MockTransport(handler),
    )
    specs = build_tool_specs(sample_schemas)
    conv = provider.new_conversation("SYSTEM", specs)
    conv.add_user("sesi 45 yap")

    first = await conv.generate()
    assert len(first.tool_calls) == 1
    tc = first.tool_calls[0]
    assert tc.name == "volume__set"
    assert tc.arguments == {"level": 45}

    conv.add_tool_results([(tc, {"ok": True, "data": {"level": 45}})])
    second = await conv.generate()
    assert second.text == "Ses 45 oldu."

    req1 = seen_requests[0]
    assert req1["stream"] is False
    assert req1["keep_alive"] == "10m"
    assert req1["options"]["temperature"] == 0.2
    tool_names = [t["function"]["name"] for t in req1["tools"]]
    assert "volume__set" in tool_names

    req2 = seen_requests[1]
    roles = [m["role"] for m in req2["messages"]]
    assert roles == ["system", "user", "assistant", "tool"]
    assert req2["messages"][-1]["tool_name"] == "volume__set"


async def test_ollama_trim_preserves_tool_pairs(sample_schemas) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "ok"}})

    provider = OllamaProvider(transport=httpx.MockTransport(handler))
    conv = provider.new_conversation("SYS", build_tool_specs(sample_schemas))
    conv.add_user("u1")
    conv._messages.append({"role": "assistant", "content": "", "tool_calls": []})
    conv._messages.append({"role": "tool", "content": "{}", "tool_name": "volume__get"})
    conv.add_user("u2")
    conv._messages.append({"role": "assistant", "content": "r2"})

    conv.trim(1)
    assert [m["role"] for m in conv._messages] == ["system", "user", "assistant"]
    assert conv._messages[1]["content"] == "u2"

    conv.trim(0)
    assert [m["role"] for m in conv._messages] == ["system"]


async def test_ollama_errors(sample_schemas) -> None:
    def not_found(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model not found"})

    p404 = OllamaProvider(model="qwen2.5:7b", transport=httpx.MockTransport(not_found))
    c404 = p404.new_conversation("SYS", [])
    c404.add_user("hi")
    with pytest.raises(LLMError, match="ollama pull qwen2.5:7b"):
        await c404.generate()

    def conn_err(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    p_down = OllamaProvider(transport=httpx.MockTransport(conn_err))
    c_down = p_down.new_conversation("SYS", [])
    c_down.add_user("hi")
    with pytest.raises(LLMUnavailableError, match="ollama serve"):
        await c_down.generate()
