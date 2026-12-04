"""Ollama /api/chat LLM provider using httpx."""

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
from khaos_brain.tools import ToolSpec, strip_ollama_metadata

logger = logging.getLogger(__name__)


def _format_ollama_tools(tools: list[ToolSpec]) -> list[dict[str, Any]]:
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
            logger.warning("Failed to parse Ollama tool arguments JSON: %s", text[:200])
    return {}


class OllamaConversation(Conversation):
    """Conversation state for Ollama /api/chat."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        base_url: str,
        model: str,
        system_prompt: str,
        tools: list[ToolSpec],
    ) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._tools = _format_ollama_tools(tools)
        self._messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]

    def add_user(self, text: str) -> None:
        self._messages.append({"role": "user", "content": text})

    async def generate(self) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": self._messages,
            "stream": False,
            "keep_alive": "10m",
            "options": {"temperature": 0.2, "num_predict": 120},
        }
        if self._tools:
            payload["tools"] = self._tools

        url = f"{self._base_url}/api/chat"
        try:
            resp = await self._client.post(url, json=payload)
        except (httpx.ConnectError, httpx.TimeoutException, httpx.RequestError) as exc:
            raise LLMUnavailableError(
                f"Ollama'ya ulaşılamadı ({self._base_url}): ollama serve çalışıyor mu?"
            ) from exc

        if resp.status_code == 404:
            raise LLMError(
                f"Ollama modeli bulunamadı: '{self._model}'. 'ollama pull {self._model}' komutunu çalıştırın."
            )
        if resp.status_code >= 400:
            raise LLMError(f"Ollama HTTP {resp.status_code}: {resp.text[:300]}")

        try:
            data = resp.json()
        except ValueError as exc:
            raise LLMError(f"Ollama geçersiz JSON döndürdü: {exc}") from exc

        message = data.get("message")
        if not isinstance(message, dict):
            raise LLMError(f"Ollama yanıtında 'message' alanı eksik: {str(data)[:300]}")

        self._messages.append(message)

        raw_content = message.get("content")
        text = raw_content.strip() if isinstance(raw_content, str) and raw_content.strip() else None

        tool_calls: list[ToolCall] = []
        for idx, tc in enumerate(message.get("tool_calls") or []):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or {}
            name = fn.get("name")
            if not isinstance(name, str) or not name:
                continue
            call_id = tc.get("id")
            if not isinstance(call_id, str) or not call_id:
                call_id = f"ollama-{idx}"
            args = _parse_arguments(fn.get("arguments"))
            tool_calls.append(ToolCall(id=call_id, name=name, arguments=args))

        return LLMResponse(text=text, tool_calls=tool_calls, raw=data)

    def add_tool_results(self, results: list[tuple[ToolCall, dict[str, Any]]]) -> None:
        for tc, result in results:
            self._messages.append(
                {
                    "role": "tool",
                    "content": json.dumps(result, ensure_ascii=False),
                    "tool_name": tc.name,
                }
            )

    def trim(self, max_turns: int) -> None:
        if max_turns <= 0:
            self._messages = self._messages[:1]
            return
        rest = self._messages[1:]
        user_indices = [idx for idx, msg in enumerate(rest) if msg.get("role") == "user"]
        if len(user_indices) <= max_turns:
            return
        cut_idx = user_indices[-max_turns]
        self._messages = [self._messages[0], *rest[cut_idx:]]


class OllamaProvider(LLMProvider):
    """LLMProvider backed by local Ollama HTTP API."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "qwen2.5:7b",
        vision_model: str = "llama3.2-vision",
        timeout_s: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._vision_model = vision_model
        self._client = client or httpx.AsyncClient(
            timeout=timeout_s,
            transport=transport,
        )

    def new_conversation(self, system_prompt: str, tools: list[ToolSpec]) -> OllamaConversation:
        return OllamaConversation(
            client=self._client,
            base_url=self._base_url,
            model=self._model,
            system_prompt=system_prompt,
            tools=tools,
        )

    async def analyze_image(
        self,
        prompt: str,
        image_b64: str,
        mime_type: str = "image/png",
    ) -> str:
        """Analyze a screenshot via local Ollama vision model, with clear setup hint if missing."""
        payload = {
            "model": self._vision_model,
            "messages": [
                {
                    "role": "system",
                    "content": "Ekran görüntüsünü Türkçe, kısa ve anlaşılır şekilde özetle.",
                },
                {
                    "role": "user",
                    "content": prompt,
                    "images": [image_b64],
                },
            ],
            "stream": False,
            "options": {"temperature": 0.2, "num_predict": 220},
        }
        url = f"{self._base_url}/api/chat"
        try:
            resp = await self._client.post(url, json=payload)
        except (httpx.ConnectError, httpx.TimeoutException, httpx.RequestError) as exc:
            raise LLMUnavailableError(
                f"Ollama'ya ulaşılamadı ({self._base_url}): ollama serve çalışıyor mu?"
            ) from exc

        if resp.status_code == 404:
            return (
                f"Yerel görme modeli ('{self._vision_model}') yüklü değil. "
                f"'ollama pull {self._vision_model}' çalıştırın veya Gemini sağlayıcısına geçin."
            )
        if resp.status_code >= 400:
            raise LLMError(f"Ollama Vision HTTP {resp.status_code}: {resp.text[:300]}")

        try:
            data = resp.json()
        except ValueError as exc:
            raise LLMError(f"Ollama geçersiz JSON döndürdü: {exc}") from exc

        content = (data.get("message") or {}).get("content")
        return content.strip() if isinstance(content, str) and content.strip() else "Ekran görüntüsü yorumlanamadı."
