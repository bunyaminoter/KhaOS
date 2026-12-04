"""Tests for 'Hey KhaOS' wake-phrase matching and confirmation state flag."""

from __future__ import annotations

from typing import Any

from khaos_brain.agent import Agent
from khaos_brain.audio.wakeword import is_session_close_command, match_wake_phrase
from khaos_brain.config import (
    BrainSettings,
    default_session_wake_phrases,
    default_wake_phrases,
)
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


def test_session_wake_phrases_and_close_commands() -> None:
    initial = default_wake_phrases()
    session = default_session_wake_phrases()

    # Bare "KhaOS" must NOT match initial wake_phrases, MUST match session_wake_phrases
    assert match_wake_phrase("KhaOS YouTube'u aç", initial) == (False, "")
    assert match_wake_phrase("Khoas", initial) == (False, "")
    assert match_wake_phrase("Hey Khoas", initial) == (True, "")

    assert match_wake_phrase("KhaOS YouTube'u aç", session) == (True, "YouTube'u aç")
    assert match_wake_phrase("Khoas", session) == (True, "")
    assert match_wake_phrase("Ee KhaOS sesi aç", session) == (True, "sesi aç")
    # Mid-sentence non-filler mention must not false-trigger single-word wake
    assert match_wake_phrase("Biraz KhaOS gibi oldu", session) == (False, "")
    # Repeated ambient hallucination must not trigger
    assert match_wake_phrase("Khaos Khaos Khaos", session) == (False, "")

    # Session close vs PC/app close distinction
    assert is_session_close_command("KhaOS kendini kapat") is True
    assert is_session_close_command("Hei KhaOS, kendin kapat") is True
    assert match_wake_phrase("Hei KhaOS, kendin kapat", session) == (True, "kendin kapat")
    assert match_wake_phrase("Hei KhaOS, kendin kapat", initial) == (True, "kendin kapat")
    assert is_session_close_command("KhaOS kapan") is True
    assert is_session_close_command("kendini kapat") is True
    assert is_session_close_command("kapan") is True
    assert is_session_close_command("oturumu bitir") is True
    assert is_session_close_command("KhaOS'u kapat") is True

    assert is_session_close_command("KhaOS bilgisayarı kapat") is False
    assert is_session_close_command("bilgisayarı kapat") is False
    assert is_session_close_command("KhaOS YouTube'u kapat") is False
    assert is_session_close_command("Google Chrome'u kapat") is False

    # Phonetic STT wake variants
    assert match_wake_phrase("Caos, YouTube aç", session) == (True, "YouTube aç")
    assert match_wake_phrase("Kalsu Chrome aç", session) == (True, "Chrome aç")
    assert match_wake_phrase("Hey klaus, ses aç", initial) == (True, "ses aç")
