"""Base abstractions and data models for KhaOS Brain LLM providers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from khaos_brain.tools import ToolSpec


class LLMError(RuntimeError):
    """Raised when an LLM request fails."""


class LLMUnavailableError(LLMError):
    """Raised when the configured LLM backend is unreachable or timed out."""


@dataclass(frozen=True)
class ToolCall:
    """Normalized tool call emitted by an LLM."""

    id: str
    name: str  # Encoded tool name (e.g. 'volume__set')
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class LLMResponse:
    """Normalized LLM generation result."""

    text: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: Any = None


class Conversation(Protocol):
    """Provider-specific stateful conversation session."""

    def add_user(self, text: str) -> None:
        """Append a user text turn to the conversation history."""
        ...

    async def generate(self) -> LLMResponse:
        """Generate the next assistant turn and record it in history."""
        ...

    def add_tool_results(self, results: list[tuple[ToolCall, dict[str, Any]]]) -> None:
        """Append tool execution results to the conversation history."""
        ...

    def trim(self, max_turns: int) -> None:
        """Trim history to at most max_turns user turns without splitting tool pairs."""
        ...


class LLMProvider(Protocol):
    """Factory for provider-specific Conversation instances."""

    def new_conversation(self, system_prompt: str, tools: list[ToolSpec]) -> Conversation:
        """Create a new conversation configured with system prompt and tool schemas."""
        ...

    async def analyze_image(
        self,
        prompt: str,
        image_b64: str,
        mime_type: str = "image/png",
    ) -> str:
        """Analyze an image with an optional Turkish user prompt."""
        ...
