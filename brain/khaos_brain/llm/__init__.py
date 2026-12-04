"""LLM provider factory and exports."""

from __future__ import annotations

from khaos_brain.config import BrainSettings, resolve_gemini_key, resolve_groq_key
from khaos_brain.llm.base import (
    Conversation,
    LLMError,
    LLMProvider,
    LLMResponse,
    LLMUnavailableError,
    ToolCall,
)
from khaos_brain.llm.fake import FakeLLMProvider
from khaos_brain.llm.gemini import GeminiProvider
from khaos_brain.llm.groq import GroqProvider
from khaos_brain.llm.ollama import OllamaProvider


def create_provider(settings: BrainSettings) -> LLMProvider:
    """Instantiate the configured LLMProvider from BrainSettings."""
    if settings.provider == "ollama":
        return OllamaProvider(
            base_url=settings.ollama_url,
            model=settings.ollama_model,
            vision_model=settings.ollama_vision_model,
            timeout_s=settings.llm_timeout_s,
        )
    if settings.provider == "gemini":
        api_key = resolve_gemini_key(settings)
        if not api_key:
            raise ValueError(
                "Gemini sağlayıcısı seçildi ancak GEMINI_API_KEY ortam değişkeni "
                "veya brain.json içinde gemini_api_key tanımlı değil."
            )
        return GeminiProvider(
            api_key=api_key,
            model=settings.gemini_model,
            smart_model=settings.gemini_smart_model,
            hybrid_routing=settings.gemini_hybrid_routing,
            thinking_budget=settings.gemini_thinking_budget,
            timeout_s=settings.llm_timeout_s,
        )
    if settings.provider == "groq":
        groq_key = resolve_groq_key(settings)
        if not groq_key:
            raise ValueError(
                "Groq sağlayıcısı seçildi ancak GROQ_API_KEY ortam değişkeni "
                "veya brain.json içinde groq_api_key tanımlı değil."
            )
        fallback: LLMProvider | None = None
        gemini_key = resolve_gemini_key(settings)
        if gemini_key:
            fallback = GeminiProvider(
                api_key=gemini_key,
                model=settings.gemini_model,
                smart_model=settings.gemini_smart_model,
                hybrid_routing=settings.gemini_hybrid_routing,
                thinking_budget=settings.gemini_thinking_budget,
                timeout_s=settings.llm_timeout_s,
            )
        secondary_groq = (
            "qwen/qwen3.8-27b"
            if settings.groq_model == "openai/gpt-oss-20b"
            else "openai/gpt-oss-20b"
        )
        return GroqProvider(
            api_key=groq_key,
            model=settings.groq_model,
            secondary_model=secondary_groq,
            fallback_provider=fallback,
            hybrid_routing=settings.gemini_hybrid_routing,
            timeout_s=settings.llm_timeout_s,
        )
    if settings.provider == "fake":
        return FakeLLMProvider()
    raise ValueError(f"Unsupported LLM provider: {settings.provider}")


__all__ = [
    "Conversation",
    "FakeLLMProvider",
    "GeminiProvider",
    "GroqProvider",
    "LLMError",
    "LLMProvider",
    "LLMResponse",
    "LLMUnavailableError",
    "OllamaProvider",
    "ToolCall",
    "create_provider",
]
