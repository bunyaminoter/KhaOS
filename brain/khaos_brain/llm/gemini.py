"""Google Gemini generateContent LLM provider using httpx."""

from __future__ import annotations

import asyncio
import copy
import logging
from collections.abc import Callable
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
from khaos_brain.tools import ToolSpec, sanitize_schema

logger = logging.getLogger(__name__)

_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
_TRANSIENT_HTTP_CODES = frozenset({429, 500, 502, 503, 504})


async def _post_gemini_with_fallback(
    *,
    client: httpx.AsyncClient,
    api_key: str,
    models: list[str],
    build_body_fn: Callable[[str], dict[str, Any]],
    retry_delay_s: float = 0.5,
) -> httpx.Response:
    """POST to Gemini generateContent with transient retry and fallback across models."""
    candidates = list(dict.fromkeys(m for m in models if m))
    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
    }
    last_resp: httpx.Response | None = None

    for model in candidates:
        url = f"{_GEMINI_API_BASE}/{model}:generateContent"
        body = build_body_fn(model)
        for attempt in range(2):
            try:
                resp = await client.post(url, headers=headers, json=body)
            except (httpx.ConnectError, httpx.TimeoutException, httpx.RequestError) as exc:
                raise LLMUnavailableError("Gemini API'ye ulaşılamadı.") from exc

            if resp.status_code < 400:
                return resp

            last_resp = resp
            if resp.status_code not in _TRANSIENT_HTTP_CODES:
                raise LLMError(f"Gemini HTTP {resp.status_code}: {resp.text[:300]}")

            logger.warning(
                "Gemini HTTP %d on model=%s (attempt %d/2); retrying/falling back",
                resp.status_code,
                model,
                attempt + 1,
            )
            if attempt == 0 and retry_delay_s > 0:
                await asyncio.sleep(retry_delay_s)

    assert last_resp is not None
    raise LLMError(f"Gemini HTTP {last_resp.status_code}: {last_resp.text[:300]}")

_COMPLEX_KEYWORDS = (
    "analiz",
    "karşılaştır",
    "özetle",
    "detaylı",
    "açıkla",
    "neden",
    "kod",
    "hata",
    "debug",
    "planla",
    "rapor",
    "brifing",
    "mail",
    "takvim",
    "dün ne",
    "hatırla",
    "ekran",
    "görüntü",
    "hesapla",
    "çevir",
)


def is_complex_query(text: str) -> bool:
    """Return True if the prompt warrants a larger reasoning/smart Gemini model."""
    clean = text.strip()
    if len(clean) >= 130 or len(clean.split()) >= 22:
        return True
    lowered = clean.replace("İ", "i").replace("I", "ı").lower()
    return any(kw in lowered for kw in _COMPLEX_KEYWORDS)


def _format_gemini_tools(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    declarations: list[dict[str, Any]] = []
    for spec in tools:
        decl: dict[str, Any] = {
            "name": spec.name_encoded,
            "description": spec.description,
        }
        sanitized = sanitize_schema(spec.parameters)
        if sanitized.get("properties"):
            decl["parameters"] = sanitized
        declarations.append(decl)
    return [{"functionDeclarations": declarations}] if declarations else []


def _is_user_text_turn(content: dict[str, Any]) -> bool:
    if content.get("role") != "user":
        return False
    parts = content.get("parts") or []
    return not any(isinstance(p, dict) and "functionResponse" in p for p in parts)


class GeminiConversation(Conversation):
    """Conversation state for Gemini generateContent."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        api_key: str,
        model: str,
        system_prompt: str,
        tools: list[ToolSpec],
        smart_model: str | None = None,
        hybrid_routing: bool = False,
        thinking_budget: int | None = None,
        retry_delay_s: float = 0.5,
    ) -> None:
        self._client = client
        self._api_key = api_key
        self._model = model
        self._smart_model = smart_model
        self._hybrid_routing = hybrid_routing
        self._thinking_budget = thinking_budget
        self._retry_delay_s = retry_delay_s
        self._turn_model = model
        self._system_prompt = system_prompt
        self._tools = _format_gemini_tools(tools)
        self._contents: list[dict[str, Any]] = []
        self._call_counter = 0

    def add_user(self, text: str) -> None:
        if self._hybrid_routing and self._smart_model and is_complex_query(text):
            self._turn_model = self._smart_model
        else:
            self._turn_model = self._model
        logger.info("Gemini route: %s", self._turn_model)
        self._contents.append({"role": "user", "parts": [{"text": text}]})

    async def generate(self) -> LLMResponse:
        alternate = (
            self._model if self._turn_model == self._smart_model else self._smart_model
        )
        candidate_models = [self._turn_model]
        if alternate:
            candidate_models.append(alternate)

        def _build_body(target_model: str) -> dict[str, Any]:
            gen_cfg: dict[str, Any] = {"temperature": 0.2}
            if self._thinking_budget is not None and "lite" not in target_model.lower():
                gen_cfg["thinkingConfig"] = {"thinkingBudget": self._thinking_budget}
            payload: dict[str, Any] = {
                "systemInstruction": {"parts": [{"text": self._system_prompt}]},
                "contents": self._contents,
                "generationConfig": gen_cfg,
            }
            if self._tools:
                payload["tools"] = self._tools
            return payload

        resp = await _post_gemini_with_fallback(
            client=self._client,
            api_key=self._api_key,
            models=candidate_models,
            build_body_fn=_build_body,
            retry_delay_s=self._retry_delay_s,
        )

        try:
            data = resp.json()
        except ValueError as exc:
            raise LLMError(f"Gemini geçersiz JSON döndürdü: {exc}") from exc

        candidates = data.get("candidates") or []
        if not candidates or not isinstance(candidates[0], dict):
            raise LLMError(f"Gemini aday yanıt döndürmedi: {str(data)[:300]}")

        content = candidates[0].get("content")
        if not isinstance(content, dict):
            raise LLMError(f"Gemini yanıtında 'content' eksik: {str(data)[:300]}")

        # Preserve full model content verbatim (including thoughtSignature in parts)
        self._contents.append(copy.deepcopy(content))

        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for part in content.get("parts") or []:
            if not isinstance(part, dict):
                continue
            if isinstance(part.get("text"), str) and part["text"].strip():
                text_parts.append(part["text"].strip())
            fc = part.get("functionCall")
            if isinstance(fc, dict):
                name = fc.get("name")
                if not isinstance(name, str) or not name:
                    continue
                self._call_counter += 1
                call_id = fc.get("id")
                if not isinstance(call_id, str) or not call_id:
                    call_id = f"gemini-{self._call_counter}"
                raw_args = fc.get("args")
                args = dict(raw_args) if isinstance(raw_args, dict) else {}
                tool_calls.append(ToolCall(id=call_id, name=name, arguments=args))

        text = "\n".join(text_parts) if text_parts else None
        return LLMResponse(text=text, tool_calls=tool_calls, raw=data)

    def add_tool_results(self, results: list[tuple[ToolCall, dict[str, Any]]]) -> None:
        parts: list[dict[str, Any]] = []
        for tc, result in results:
            response_obj = result if isinstance(result, dict) else {"result": result}
            parts.append(
                {
                    "functionResponse": {
                        "name": tc.name,
                        "response": response_obj,
                    }
                }
            )
        if parts:
            self._contents.append({"role": "user", "parts": parts})

    def trim(self, max_turns: int) -> None:
        if max_turns <= 0:
            self._contents.clear()
            return
        user_indices = [
            idx for idx, item in enumerate(self._contents) if _is_user_text_turn(item)
        ]
        if len(user_indices) <= max_turns:
            return
        cut_idx = user_indices[-max_turns]
        self._contents = self._contents[cut_idx:]


class GeminiProvider(LLMProvider):
    """LLMProvider backed by Google Gemini REST API."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        smart_model: str | None = None,
        hybrid_routing: bool = False,
        thinking_budget: int | None = 0,
        retry_delay_s: float = 0.5,
        timeout_s: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._smart_model = smart_model
        self._hybrid_routing = hybrid_routing
        self._thinking_budget = thinking_budget
        self._retry_delay_s = retry_delay_s
        self._client = client or httpx.AsyncClient(
            timeout=timeout_s,
            transport=transport,
        )

    def new_conversation(self, system_prompt: str, tools: list[ToolSpec]) -> GeminiConversation:
        return GeminiConversation(
            client=self._client,
            api_key=self._api_key,
            model=self._model,
            system_prompt=system_prompt,
            tools=tools,
            smart_model=self._smart_model,
            hybrid_routing=self._hybrid_routing,
            thinking_budget=self._thinking_budget,
            retry_delay_s=self._retry_delay_s,
        )

    async def analyze_image(
        self,
        prompt: str,
        image_b64: str,
        mime_type: str = "image/png",
    ) -> str:
        """Analyze a screenshot or image using Gemini's native multimodal vision API."""
        vision_model = self._smart_model or self._model
        candidate_models = [vision_model]
        if self._model and self._model != vision_model:
            candidate_models.append(self._model)

        def _build_body(target_model: str) -> dict[str, Any]:
            gen_cfg: dict[str, Any] = {"temperature": 0.2}
            if self._thinking_budget is not None and "lite" not in target_model.lower():
                gen_cfg["thinkingConfig"] = {"thinkingBudget": self._thinking_budget}
            return {
                "systemInstruction": {
                    "parts": [
                        {
                            "text": (
                                "Kullanıcının bilgisayar ekran görüntüsünü Türkçe olarak, kısa ve net açıkla. "
                                "Hata varsa sebebini ve kısa çözümünü söyle."
                            )
                        }
                    ]
                },
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {"text": prompt},
                            {"inlineData": {"mimeType": mime_type, "data": image_b64}},
                        ],
                    }
                ],
                "generationConfig": gen_cfg,
            }

        resp = await _post_gemini_with_fallback(
            client=self._client,
            api_key=self._api_key,
            models=candidate_models,
            build_body_fn=_build_body,
            retry_delay_s=self._retry_delay_s,
        )

        try:
            data = resp.json()
        except ValueError as exc:
            raise LLMError(f"Gemini geçersiz JSON döndürdü: {exc}") from exc

        candidates = data.get("candidates") or []
        content = candidates[0].get("content") if candidates and isinstance(candidates[0], dict) else None
        if not isinstance(content, dict):
            raise LLMError("Gemini görme yanıtı alınamadı.")

        parts = [
            p["text"].strip()
            for p in (content.get("parts") or [])
            if isinstance(p, dict) and isinstance(p.get("text"), str) and p["text"].strip()
        ]
        return "\n".join(parts) if parts else "Ekranda belirgin bir içerik algılanamadı."
