"""Tests for GeminiProvider using httpx.MockTransport."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from khaos_brain.llm.base import LLMError
from khaos_brain.llm.gemini import GeminiProvider
from khaos_brain.tools import build_tool_specs


async def test_gemini_preserves_thought_signature_and_uses_header_key(sample_schemas) -> None:
    seen_bodies: list[dict[str, Any]] = []
    call_idx = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        call_idx += 1
        assert request.headers["x-goog-api-key"] == "secret-key-123"
        assert "secret-key-123" not in str(request.url)
        body = json.loads(request.content.decode("utf-8"))
        seen_bodies.append(body)

        if call_idx == 1:
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [
                                    {
                                        "functionCall": {
                                            "name": "volume__set",
                                            "args": {"level": 25},
                                        },
                                        "thoughtSignature": "sig-xyz-999",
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
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [{"text": "Ses yüzde 25 yapıldı."}],
                        }
                    }
                ]
            },
        )

    provider = GeminiProvider(
        api_key="secret-key-123",
        model="gemini-2.5-flash",
        transport=httpx.MockTransport(handler),
    )
    conv = provider.new_conversation("SYSTEM", build_tool_specs(sample_schemas))
    conv.add_user("sesi 25 yap")

    r1 = await conv.generate()
    assert len(r1.tool_calls) == 1
    assert r1.tool_calls[0].name == "volume__set"
    assert r1.tool_calls[0].arguments == {"level": 25}

    conv.add_tool_results([(r1.tool_calls[0], {"ok": True, "data": {"level": 25}})])
    r2 = await conv.generate()
    assert r2.text == "Ses yüzde 25 yapıldı."

    # Check empty object tool omitted parameters
    decls = {
        d["name"]: d for d in seen_bodies[0]["tools"][0]["functionDeclarations"]
    }
    assert "parameters" not in decls["system__stats"]

    # Check verbatim preservation of thoughtSignature in second request
    second_contents = seen_bodies[1]["contents"]
    assert second_contents[1]["parts"][0]["thoughtSignature"] == "sig-xyz-999"
    assert second_contents[2]["role"] == "user"
    assert second_contents[2]["parts"][0]["functionResponse"] == {
        "name": "volume__set",
        "response": {"ok": True, "data": {"level": 25}},
    }


async def test_gemini_http_error_does_not_leak_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="Bad Request: invalid model")

    provider = GeminiProvider(
        api_key="super-secret",
        transport=httpx.MockTransport(handler),
    )
    conv = provider.new_conversation("SYS", [])
    conv.add_user("merhaba")

    with pytest.raises(LLMError) as exc_info:
        await conv.generate()
    assert "Gemini HTTP 400" in str(exc_info.value)
    assert "super-secret" not in str(exc_info.value)


async def test_gemini_hybrid_routing_and_thinking_budget() -> None:
    seen_urls: list[str] = []
    seen_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        seen_bodies.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"role": "model", "parts": [{"text": "Hazır."}]}}
                ]
            },
        )

    provider = GeminiProvider(
        api_key="test-key",
        model="gemini-3.5-flash-lite",
        smart_model="gemini-3.5-flash",
        hybrid_routing=True,
        thinking_budget=0,
        transport=httpx.MockTransport(handler),
    )
    conv = provider.new_conversation("SYS", [])

    # 1) Simple query -> routes to fast lite model without thinkingConfig
    conv.add_user("Ne yapıyorsun canım?")
    await conv.generate()
    assert "gemini-3.5-flash-lite:generateContent" in seen_urls[0]
    assert "thinkingConfig" not in seen_bodies[0]["generationConfig"]

    # 2) Complex query -> routes to smart model with thinkingBudget=0
    conv.add_user("Bu hatayı detaylı analiz et ve nedenini açıkla")
    await conv.generate()
    assert "gemini-3.5-flash:generateContent" in seen_urls[1]
    assert seen_bodies[1]["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}


async def test_windows_sapi_tts_invokes_speak_fn() -> None:
    from khaos_brain.audio.tts import WindowsSapiTTS

    spoken: list[str] = []
    tts = WindowsSapiTTS(speak_fn=lambda text: spoken.append(text) or True)
    await tts.say("Merhaba KhaOS")
    await tts.say("   ")
    assert spoken == ["Merhaba KhaOS"]


async def test_gemini_503_retries_and_falls_back_to_smart_model() -> None:
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if "gemini-3.5-flash-lite:generateContent" in str(request.url):
            return httpx.Response(
                503,
                json={"error": {"code": 503, "message": "high demand", "status": "UNAVAILABLE"}},
            )
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"role": "model", "parts": [{"text": "Yedek modelden yanıt."}]}}
                ]
            },
        )

    provider = GeminiProvider(
        api_key="test-key",
        model="gemini-3.5-flash-lite",
        smart_model="gemini-3.5-flash",
        hybrid_routing=True,
        thinking_budget=0,
        retry_delay_s=0.0,
        transport=httpx.MockTransport(handler),
    )
    conv = provider.new_conversation("SYS", [])
    conv.add_user("Naber?")
    res = await conv.generate()
    assert res.text == "Yedek modelden yanıt."
    assert len(seen_urls) == 3
    assert "gemini-3.5-flash-lite" in seen_urls[0]
    assert "gemini-3.5-flash-lite" in seen_urls[1]
    assert "gemini-3.5-flash:generateContent" in seen_urls[2]
