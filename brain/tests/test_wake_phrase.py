"""Tests for 'Hey KhaOS' wake-phrase matching and confirmation state flag."""

from __future__ import annotations

from typing import Any

from khaos_brain.agent import Agent
from khaos_brain.audio.wakeword import match_wake_phrase
from khaos_brain.config import BrainSettings, default_wake_phrases
from khaos_brain.llm.base import LLMResponse, ToolCall
from khaos_brain.llm.fake import FakeLLMProvider


class _StubCore:
    def __init__(self, schemas: list[dict[str, Any]]) -> None:
        self._schemas = schemas

    async def list_actions(self) -> list[dict[str, Any]]:
        return self._schemas

    async def call(self, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"ok": True, "data": {}}


def test_match_wake_phrase_variants() -> None:
    phrases = default_wake_phrases()

    assert match_wake_phrase("Hey KhaOS", phrases) == (True, "")
    assert match_wake_phrase("Hey keos", phrases) == (True, "")
    assert match_wake_phrase("Hey keos, sesi aç", phrases) == (True, "sesi aç")
    assert match_wake_phrase("Hey kaos, ses seviyesi kaç?", phrases) == (
        True,
        "ses seviyesi kaç?",
    )
    assert match_wake_phrase("EY KAOS sesi yüzde kırk yap", phrases) == (
        True,
        "sesi yüzde kırk yap",
    )
    assert match_wake_phrase("Ee hey khaos spotify aç", phrases) == (True, "spotify aç")
    assert match_wake_phrase("Hey K.O.S. ses kaç?", phrases) == (True, "ses kaç?")
    assert match_wake_phrase("Hey Khaos, Hey Keos, Hey Keos.", phrases) == (True, "")
    assert match_wake_phrase("Hey KhaOS, hey kaos, sesi kıs", phrases) == (True, "sesi kıs")
    assert match_wake_phrase("Bugün hava çok güzel", phrases) == (False, "")
    assert match_wake_phrase("Merhaba, sesi kapatır mısın", phrases) == (False, "")


async def test_agent_has_pending_confirmation_flag(sample_schemas) -> None:
    core = _StubCore(sample_schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(
                tool_calls=[
                    ToolCall(id="1", name="system__shutdown", arguments={"delay_s": 5})
                ]
            )
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    assert agent.has_pending_confirmation is False
    await agent.handle("bilgisayarı kapat")
    assert agent.has_pending_confirmation is True

    await agent.handle("hayır")
    assert agent.has_pending_confirmation is False
