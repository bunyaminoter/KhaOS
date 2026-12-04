"""Tests for Layered GroqProvider (LPU fast path + Gemini/fallback Layer 2)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from khaos_brain.llm.base import LLMError, LLMResponse
from khaos_brain.llm.fake import FakeLLMProvider
from khaos_brain.llm.groq import GroqProvider
from khaos_brain.tools import build_tool_specs


async def test_groq_tool_calling_and_error_key_masking(sample_schemas) -> None:
    seen_bodies: list[dict[str, Any]] = []
    call_idx = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        call_idx += 1
        assert request.headers["authorization"] == "Bearer gsk-secret-key-xyz"
        body = json.loads(request.content.decode("utf-8"))
        seen_bodies.append(body)
        if call_idx == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "volume__set",
                                            "arguments": json.dumps({"level": 35}),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"role": "assistant", "content": "Ses yüzde 35 yapıldı."}}
                ]
            },
        )

    provider = GroqProvider(
        api_key="gsk-secret-key-xyz",
        model="llama-3.3-70b-versatile",
        hybrid_routing=False,
        transport=httpx.MockTransport(handler),
    )
    conv = provider.new_conversation("SYS", build_tool_specs(sample_schemas))
    conv.add_user("sesi 35 yap")

    r1 = await conv.generate()
    assert len(r1.tool_calls) == 1
    assert r1.tool_calls[0].name == "volume__set"
    assert r1.tool_calls[0].arguments == {"level": 35}

    conv.add_tool_results([(r1.tool_calls[0], {"ok": True, "data": {"level": 35}})])
    r2 = await conv.generate()
    assert r2.text == "Ses yüzde 35 yapıldı."
    assert seen_bodies[1]["messages"][-1]["role"] == "tool"
    assert seen_bodies[1]["messages"][-1]["tool_call_id"] == "call_1"

    # Non-fallback HTTP 401 never leaks api_key
    def err_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="Unauthorized invalid key")

    err_prov = GroqProvider(
        api_key="gsk-secret-key-xyz",
        transport=httpx.MockTransport(err_handler),
    )
    c2 = err_prov.new_conversation("SYS", [])
    c2.add_user("selam")
    with pytest.raises(LLMError) as exc_info:
        await c2.generate()
    assert "Groq HTTP 401" in str(exc_info.value)
    assert "gsk-secret-key-xyz" not in str(exc_info.value)


async def test_groq_falls_back_to_layer2_on_429_and_tool_use_failed() -> None:
    def handler_429(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"message": "Rate limit exceeded"}})

    def handler_tool_err(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"code": "tool_use_failed", "message": "bad tool"}})

    fallback1 = FakeLLMProvider([LLMResponse(text="Katman 2 yanıtı (429 sonrası)")])
    prov1 = GroqProvider(
        api_key="gsk-1",
        fallback_provider=fallback1,
        hybrid_routing=False,
        transport=httpx.MockTransport(handler_429),
    )
    c1 = prov1.new_conversation("SYS", [])
    c1.add_user("naber?")
    r1 = await c1.generate()
    assert r1.text == "Katman 2 yanıtı (429 sonrası)"

    fallback2 = FakeLLMProvider([LLMResponse(text="Katman 2 yanıtı (tool_use_failed sonrası)")])
    prov2 = GroqProvider(
        api_key="gsk-2",
        fallback_provider=fallback2,
        hybrid_routing=False,
        transport=httpx.MockTransport(handler_tool_err),
    )
    c2 = prov2.new_conversation("SYS", [])
    c2.add_user("sesi aç")
    r2 = await c2.generate()
    assert r2.text == "Katman 2 yanıtı (tool_use_failed sonrası)"


async def test_groq_escalates_complex_queries_and_delegates_vision() -> None:
    groq_called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal groq_called
        groq_called = True
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": "Groq hızlı"}}]},
        )

    fallback = FakeLLMProvider([LLMResponse(text="Gemini katmanı detaylı analiz yaptı.")])
    provider = GroqProvider(
        api_key="gsk-test",
        fallback_provider=fallback,
        hybrid_routing=True,
        transport=httpx.MockTransport(handler),
    )
    conv = provider.new_conversation("SYS", [])
    conv.add_user("Bu kodu detaylı analiz et ve neden yavaş olduğunu açıkla")
    res = await conv.generate()
    assert res.text == "Gemini katmanı detaylı analiz yaptı."
    assert groq_called is False

    vis = await provider.analyze_image("Ekranda ne var?", "AAAA")
    assert vis == "Ekranda kod editörü görünüyor."
