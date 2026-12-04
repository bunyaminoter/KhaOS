"""Deterministic fake LLM provider for unit tests."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from khaos_brain.llm.base import Conversation, LLMProvider, LLMResponse, ToolCall
from khaos_brain.tools import ToolSpec


class FakeConversation(Conversation):
    """Scripted conversation that returns preset responses and records interactions."""

    def __init__(
        self,
        responses: list[LLMResponse],
        system_prompt: str,
        tools: list[ToolSpec],
        recorded_tool_results: list[list[tuple[ToolCall, dict[str, Any]]]],
        recorded_users: list[str],
    ) -> None:
        self._responses = responses
        self.system_prompt = system_prompt
        self.tools = tools
        self._recorded_tool_results = recorded_tool_results
        self._recorded_users = recorded_users
        self._turns: list[dict[str, Any]] = []
        self.trim_calls: list[int] = []

    def add_user(self, text: str) -> None:
        self._recorded_users.append(text)
        self._turns.append({"role": "user", "text": text})

    async def generate(self) -> LLMResponse:
        if not self._responses:
            resp = LLMResponse(text="Tamam.")
        else:
            resp = self._responses.pop(0)
        self._turns.append({"role": "assistant", "response": resp})
        return resp

    def add_tool_results(self, results: list[tuple[ToolCall, dict[str, Any]]]) -> None:
        self._recorded_tool_results.append(list(results))
        self._turns.append({"role": "tool", "results": list(results)})

    def trim(self, max_turns: int) -> None:
        self.trim_calls.append(max_turns)


class FakeLLMProvider(LLMProvider):
    """Fake LLMProvider returning scripted LLMResponse items in order."""

    def __init__(
        self,
        responses: Sequence[LLMResponse] = (),
        *,
        vision_reply: str = "Ekranda kod editörü görünüyor.",
    ) -> None:
        self._responses = list(responses)
        self._vision_reply = vision_reply
        self.recorded_tool_results: list[list[tuple[ToolCall, dict[str, Any]]]] = []
        self.recorded_users: list[str] = []
        self.recorded_vision_calls: list[tuple[str, str]] = []
        self.conversations: list[FakeConversation] = []

    def new_conversation(self, system_prompt: str, tools: list[ToolSpec]) -> FakeConversation:
        conv = FakeConversation(
            responses=self._responses,
            system_prompt=system_prompt,
            tools=tools,
            recorded_tool_results=self.recorded_tool_results,
            recorded_users=self.recorded_users,
        )
        self.conversations.append(conv)
        return conv

    async def analyze_image(
        self,
        prompt: str,
        image_b64: str,
        mime_type: str = "image/png",
    ) -> str:
        self.recorded_vision_calls.append((prompt, mime_type))
        return self._vision_reply
