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
_FALLBACK_STATUS_CODES = frozenset({404, 429, 500, 502, 503, 504})

_CORE_TOOL_NAMES = frozenset(
    {
        "apps__open",
        "apps__close",
        "web__search",
        "web__youtube_play",
        "web__open_url",
        "whatsapp__send_message",
        "whatsapp__contacts_list",
        "volume__set",
        "volume__get",
        "media__stop",
    }
)

_PREFIX_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("media__", ("müzik", "şarkı", "çal", "duraklat", "sonraki", "önceki", "devam")),
    ("volume__", ("ses", "sustur", "kıs", "artır")),
    ("window__", ("pencere", "odak", "simge", "masaüstü")),
    ("system__", ("ekran", "parlaklık", "kilitle", "uyku", "pil", "cpu", "ram", "sistem", "görüntü", "bilgisayar")),
    ("clipboard__", ("pano", "kopyala", "yapıştır")),
    ("memory__", ("not", "hatırla", "görev", "hafıza", "dün", "kaydet", "unutma", "randevu")),
    ("vision__", ("ekran", "görüntü", "hata", "gör", "bak", "analiz")),
    ("google__", ("mail", "eposta", "e-posta", "takvim", "ajanda", "brifing", "özet", "toplantı")),
    ("weather__", ("hava", "derece", "yağmur", "kar", "güneş", "rüzgar", "sıcaklık", "soğuk", "nem", "şemsiye", "fırtına", "tahmin", "brifing")),
    ("whatsapp__", ("whatsapp", "mesaj", "rehber", "kişi", "yaz", "gönder")),
    ("apps__", ("uygulama", "liste")),
    ("mouse__", ("fare", "tıkla", "kaydır")),
    ("keyboard__", ("klavye", "tuş", "kısayol")),
)


def select_tools_for_turn(text: str, all_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Filter full tool list per turn to stay well under Groq's 8000 TPM free limit."""
    if len(all_tools) <= 12:
        return list(all_tools)

    lowered = text.replace("İ", "i").replace("I", "ı").lower()
    active_prefixes: set[str] = {
        prefix
        for prefix, keywords in _PREFIX_KEYWORDS
        if any(kw in lowered for kw in keywords)
    }

    selected: list[dict[str, Any]] = []
    for tool in all_tools:
        name = str((tool.get("function") or {}).get("name") or "")
        if name in _CORE_TOOL_NAMES or any(name.startswith(p) for p in active_prefixes):
            selected.append(tool)
    return selected or list(all_tools[:10])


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
        secondary_model: str | None = None,
        fallback_conv: Conversation | None = None,
        hybrid_routing: bool = True,
    ) -> None:
        self._client = client
        self._api_key = api_key
        self._model = model
        self._secondary_model = secondary_model if secondary_model != model else None
        self._tools = _format_groq_tools(tools)
        self._active_tools: list[dict[str, Any]] = list(self._tools)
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
        self._active_tools = select_tools_for_turn(text, self._tools)
        self._messages.append({"role": "user", "content": text})
        if self._fallback_conv is not None:
            self._fallback_conv.add_user(text)

    async def _run_fallback(self) -> LLMResponse:
        if self._in_tool_loop:
            # Tools already ran in this turn on Groq; avoid re-running unsynced user turn on Layer 2.
            return LLMResponse(text=None, tool_calls=[])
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
        candidate_models = [self._model]
        if self._secondary_model:
            candidate_models.append(self._secondary_model)

        resp: httpx.Response | None = None
        last_exc: Exception | None = None

        for idx, target_model in enumerate(candidate_models):
            payload: dict[str, Any] = {
                "model": target_model,
                "messages": self._messages,
                "temperature": 0.2,
            }
            if self._active_tools:
                payload["tools"] = self._active_tools
                payload["tool_choice"] = "auto"
                payload["parallel_tool_calls"] = False

            try:
                logger.info("Groq route: %s (tools=%d)", target_model, len(self._active_tools))
                candidate_resp = await self._client.post(_GROQ_CHAT_URL, headers=headers, json=payload)
            except (httpx.ConnectError, httpx.TimeoutException, httpx.RequestError) as exc:
                last_exc = exc
                logger.warning("Groq API unreachable on %s (%s)", target_model, exc)
                continue

            if candidate_resp.status_code < 400:
                resp = candidate_resp
                break

            should_fallback = (
                candidate_resp.status_code in _FALLBACK_STATUS_CODES
                or (candidate_resp.status_code == 400 and "tool_use_failed" in candidate_resp.text.lower())
            )
            if should_fallback:
                resp = candidate_resp
                logger.warning(
                    "Groq HTTP %d on %s (%s remaining bucket/fallback)",
                    candidate_resp.status_code,
                    target_model,
                    "trying secondary Groq model" if idx + 1 < len(candidate_models) else "falling back to Layer 2",
                )
                continue
            raise LLMError(f"Groq HTTP {candidate_resp.status_code}: {candidate_resp.text[:300]}")

        if resp is None:
            if self._fallback_conv is not None:
                return await self._run_fallback()
            raise LLMUnavailableError("Groq API'ye ulaşılamadı.") from last_exc

        if resp.status_code >= 400:
            if self._fallback_conv is not None:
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
        model: str = "qwen/qwen3.8-27b",
        secondary_model: str | None = None,
        fallback_provider: LLMProvider | None = None,
        hybrid_routing: bool = True,
        timeout_s: float = 45.0,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._secondary_model = secondary_model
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
            secondary_model=self._secondary_model,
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
