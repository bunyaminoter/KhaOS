"""Groq LPU OpenAI-compatible provider with layered fallback to Gemini/secondary LLM."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from khaos_brain.llm.base import (
    Conversation,
    LLMError,
    LLMProvider,
    LLMResponse,
    LLMUnavailableError,
    ToolCall,
)
from khaos_brain.llm.gemini import is_complex_query
from khaos_brain.tools import ToolSpec, strip_ollama_metadata

logger = logging.getLogger(__name__)

_GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
_FALLBACK_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def _format_groq_tools(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    formatted: list[dict[str, Any]] = []
    for spec in tools:
        formatted.append(
            {
                "type": "function",
                "function": {
                    "name": spec.name_encoded,
                    "description": spec.description,
                    "parameters": strip_ollama_metadata(spec.parameters),
                },
            }
        )
    return formatted


def _parse_arguments(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return dict(raw_args)
    if isinstance(raw_args, str):
        text = raw_args.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            logger.warning("Failed to parse Groq tool arguments JSON: %s", text[:200])
    return {}


class GroqConversation(Conversation):
    """Conversation state for Groq chat completions with optional Layer 2 fallback."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        api_key: str,
        model: str,
        system_prompt: str,
        tools: list[ToolSpec],
        fallback_conv: Conversation | None = None,
        hybrid_routing: bool = True,
    ) -> None:
        self._client = client
        self._api_key = api_key
        self._model = model
        self._tools = _format_groq_tools(tools)
        self._fallback_conv = fallback_conv
        self._hybrid_routing = hybrid_routing
        self._messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        self._last_user_text = ""
        self._in_tool_loop = False
        self._use_fallback_turn = False
        self._call_counter = 0

    def add_user(self, text: str) -> None:
        self._last_user_text = text
        self._in_tool_loop = False
        self._use_fallback_turn = False
        self._messages.append({"role": "user", "content": text})
        if self._fallback_conv is not None:
            self._fallback_conv.add_user(text)

    async def _run_fallback(self) -> LLMResponse:
        assert self._fallback_conv is not None
        self._use_fallback_turn = True
        return await self._fallback_conv.generate()

    async def generate(self) -> LLMResponse:
        if self._use_fallback_turn and self._fallback_conv is not None:
            return await self._fallback_conv.generate()

        if (
            not self._in_tool_loop
            and self._fallback_conv is not None
            and self._hybrid_routing
            and is_complex_query(self._last_user_text)
        ):
            logger.info("Layered route: escalating complex query to fallback provider")
            return await self._run_fallback()

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": self._messages,
            "temperature": 0.2,
        }
        if self._tools:
            payload["tools"] = self._tools
            payload["tool_choice"] = "auto"
            payload["parallel_tool_calls"] = False

        try:
            resp = await self._client.post(_GROQ_CHAT_URL, headers=headers, json=payload)
        except (httpx.ConnectError, httpx.TimeoutException, httpx.RequestError) as exc:
            if self._fallback_conv is not None:
                logger.warning("Groq API unreachable (%s); falling back to Layer 2 provider.", exc)
                return await self._run_fallback()
            raise LLMUnavailableError("Groq API'ye ulaşılamadı.") from exc

        if resp.status_code >= 400:
            should_fallback = (
                resp.status_code in _FALLBACK_STATUS_CODES
                or (resp.status_code == 400 and "tool_use_failed" in resp.text.lower())
            )
            if should_fallback and self._fallback_conv is not None:
                logger.warning(
                    "Groq HTTP %d; falling back cleanly to Layer 2 provider.",
                    resp.status_code,
                )
                return await self._run_fallback()
            raise LLMError(f"Groq HTTP {resp.status_code}: {resp.text[:300]}")

        try:
            data = resp.json()
        except ValueError as exc:
            raise LLMError(f"Groq geçersiz JSON döndürdü: {exc}") from exc

        choices = data.get("choices") or []
        msg = choices[0].get("message") if choices and isinstance(choices[0], dict) else None
        if not isinstance(msg, dict):
            raise LLMError(f"Groq yanıtında 'message' eksik: {str(data)[:300]}")

        raw_content = msg.get("content")
        text = raw_content.strip() if isinstance(raw_content, str) and raw_content.strip() else None

        tool_calls: list[ToolCall] = []
        raw_tcs = msg.get("tool_calls") or []
        for raw_tc in raw_tcs:
            if not isinstance(raw_tc, dict):
                continue
            fn = raw_tc.get("function") or {}
            name = fn.get("name")
            if not isinstance(name, str) or not name:
                continue
            self._call_counter += 1
            call_id = raw_tc.get("id")
            if not isinstance(call_id, str) or not call_id:
                call_id = f"groq-{self._call_counter}"
            args = _parse_arguments(fn.get("arguments"))
            tool_calls.append(ToolCall(id=call_id, name=name, arguments=args))

        assistant_msg: dict[str, Any] = {
            "role": "assistant",
            "content": raw_content if raw_content is not None else "",
        }
        if raw_tcs:
            assistant_msg["tool_calls"] = raw_tcs
        self._messages.append(assistant_msg)

        return LLMResponse(text=text, tool_calls=tool_calls, raw=data)

    def add_tool_results(self, results: list[tuple[ToolCall, dict[str, Any]]]) -> None:
        self._in_tool_loop = True
        if self._use_fallback_turn and self._fallback_conv is not None:
            self._fallback_conv.add_tool_results(results)
            return
        for tc, result in results:
            self._messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )

    def trim(self, max_turns: int) -> None:
        if self._fallback_conv is not None:
            self._fallback_conv.trim(max_turns)
        if max_turns <= 0:
            self._messages = self._messages[:1]
            return
        user_indices = [
            idx for idx, m in enumerate(self._messages[1:], start=1) if m.get("role") == "user"
        ]
        if len(user_indices) <= max_turns:
            return
        cut_idx = user_indices[-max_turns]
        self._messages = [self._messages[0], *self._messages[cut_idx:]]


class GroqProvider(LLMProvider):
    """Layered Groq LPU provider with automatic fallback to Layer 2 (e.g. Gemini)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "llama-3.3-70b-versatile",
        fallback_provider: LLMProvider | None = None,
        hybrid_routing: bool = True,
        timeout_s: float = 45.0,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._fallback_provider = fallback_provider
        self._hybrid_routing = hybrid_routing
        self._client = client or httpx.AsyncClient(
            timeout=timeout_s,
            transport=transport,
        )

    def new_conversation(self, system_prompt: str, tools: list[ToolSpec]) -> GroqConversation:
        fallback_conv = (
            self._fallback_provider.new_conversation(system_prompt, tools)
            if self._fallback_provider is not None
            else None
        )
        return GroqConversation(
            client=self._client,
            api_key=self._api_key,
            model=self._model,
            system_prompt=system_prompt,
            tools=tools,
            fallback_conv=fallback_conv,
            hybrid_routing=self._hybrid_routing,
        )

    async def analyze_image(
        self,
        prompt: str,
        image_b64: str,
        mime_type: str = "image/png",
    ) -> str:
        """Delegate multimodal vision analysis to the Layer 2 provider (e.g. Gemini)."""
        if self._fallback_provider is not None:
            return await self._fallback_provider.analyze_image(prompt, image_b64, mime_type)
        raise LLMError("Ekran görme için Gemini yedek anahtarı gerekli.")
