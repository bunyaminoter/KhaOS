"""Tests for SQLite FTS5 Memory, Multimodal Vision, and Gmail/Calendar integration."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from khaos_brain.agent import Agent
from khaos_brain.config import BrainSettings
from khaos_brain.integrations.google_workspace import GoogleWorkspaceClient
from khaos_brain.llm.base import LLMResponse, ToolCall
from khaos_brain.llm.fake import FakeLLMProvider
from khaos_brain.llm.gemini import GeminiProvider
from khaos_brain.llm.ollama import OllamaProvider
from khaos_brain.memory import MemoryStore


class _VisionCoreStub:
    def __init__(self, schemas: list[dict[str, Any]]) -> None:
        self._schemas = schemas
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_actions(self) -> list[dict[str, Any]]:
        return self._schemas

    async def call(self, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = dict(params or {})
        self.calls.append((name, payload))
        if name == "web.youtube_play":
            return {"ok": True, "data": {"method": "direct_video", **payload}}
        if name == "system.capture_screen":
            return {
                "ok": True,
                "data": {
                    "mime_type": "image/png",
                    "width": 1280,
                    "height": 720,
                    "image_b64": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR42mP8z8AAAAMBAQEAY3Y2AAAAAElFTkSuQmCC",
                },
            }
        return {"ok": True, "data": {"called": name, **payload}}


def test_memory_store_fts5_turkish_search_recent_and_delete(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "memory.db")
    yesterday = datetime.now() - timedelta(days=1)

    n1 = store.save(
        "Yarın saat 15:00'te göz doktoru randevusu var.",
        kind="task",
        title="Doktor randevusu",
        tags="doktor saglik",
    )
    ep = store.record_episode(
        "YouTube'da Mor ve Ötesi Bir Derdim Var şarkısını aç",
        "Video bağlantısı açıldı.",
        tools=[{"action": "web.youtube_play", "args": {"query": "Mor ve Ötesi Bir Derdim Var"}}],
        created_at=yesterday,
    )
    store.save("Türkçe şifreli görüşme notu.", kind="note", title="Görüşme")

    # Diacritic-insensitive Turkish FTS5 search ("sarki" finds "şarkısını", "gorusme" finds "Görüşme")
    sarki_hits = store.search("sarki")
    assert any(h["id"] == ep["id"] for h in sarki_hits)

    gorusme_hits = store.search("gorusme", kind="note")
    assert len(gorusme_hits) == 1

    # Recent episodes include yesterday's episode
    recent_eps = store.recent(days=2, kind="episode")
    assert len(recent_eps) == 1
    assert "Mor ve Ötesi" in recent_eps[0]["content"]

    open_items = store.list_open_tasks_and_notes()
    assert any(item["id"] == n1["id"] for item in open_items)

    assert store.delete(n1["id"]) is True
    assert store.delete(n1["id"]) is False


async def test_agent_records_episode_and_recalls_yesterday_plus_runs_core_action(
    sample_schemas: list[dict[str, Any]],
    tmp_path: Path,
) -> None:
    mem = MemoryStore(tmp_path / "memory.db")
    mem.record_episode(
        "YouTube'da Seni Dert Etmeler şarkısını aç",
        "Video bağlantısı açıldı.",
        tools=[{"action": "web.youtube_play", "args": {"query": "Seni Dert Etmeler"}}],
        created_at=datetime.now() - timedelta(days=1),
    )

    schemas = [
        *sample_schemas,
        {
            "name": "web.youtube_play",
            "description": "Play video",
            "dangerous": False,
            "params_schema": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    ]
    core = _VisionCoreStub(schemas)
    provider = FakeLLMProvider(
        [
            # Turn 1: User asks what was played yesterday and to replay it
            LLMResponse(
                tool_calls=[
                    ToolCall(id="m1", name="memory__recent", arguments={"days": 2, "kind": "episode"}),
                ]
            ),
            # LLM inspects memory result and immediately launches web__youtube_play
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="y1",
                        name="web__youtube_play",
                        arguments={"query": "Seni Dert Etmeler"},
                    )
                ]
            ),
            LLMResponse(text="Video bağlantısı açıldı."),
            # Turn 2: User saves a note, auto-recorded in memory
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="m2",
                        name="memory__save",
                        arguments={"content": "Akşam süt al", "kind": "task"},
                    )
                ]
            ),
            LLMResponse(text="Görev kaydedildi: Akşam süt al."),
        ]
    )
    agent = Agent(
        core,
        provider,
        BrainSettings(provider="fake"),
        memory=mem,
        google=GoogleWorkspaceClient(config_dir=tmp_path),
    )
    await agent.start()

    reply1 = await agent.handle("Dün dinlediğimiz Seni Dert Etmeler şarkısını tekrar aç")
    assert reply1 == "Video bağlantısı açıldı."
    assert provider.recorded_tool_results[0][0][1]["data"]["count"] == 1
    assert ("web.youtube_play", {"query": "Seni Dert Etmeler"}) in core.calls

    reply2 = await agent.handle("Not al: Akşam süt al")
    assert "Akşam süt al" in reply2
    assert len(mem.search("süt", kind="task")) == 1
    # Episode log also persisted automatically
    assert len(mem.recent(days=1, kind="episode")) >= 1


async def test_agent_screen_vision_and_gemini_ollama_providers(
    sample_schemas: list[dict[str, Any]],
    tmp_path: Path,
) -> None:
    schemas = [
        *sample_schemas,
        {
            "name": "system.capture_screen",
            "description": "Capture screen PNG",
            "dangerous": False,
            "params_schema": {
                "type": "object",
                "properties": {"max_width": {"type": "integer"}},
            },
        },
    ]
    core = _VisionCoreStub(schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="v1",
                        name="vision__analyze_screen",
                        arguments={"question": "Ekranda hangi hata var?"},
                    )
                ]
            ),
            LLMResponse(
                text="Ekranda TypeError hatası görünüyor. Değişkenin None olup olmadığını kontrol etmelisin."
            ),
        ],
        vision_reply="Ekranda Python TypeError trace görünüyor.",
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"), memory=MemoryStore(tmp_path / "m.db"))
    await agent.start()

    reply = await agent.handle("Ekranda ne hata var?")
    assert "TypeError" in reply
    assert ("system.capture_screen", {"max_width": 1280}) in core.calls
    assert provider.recorded_vision_calls == [("Ekranda hangi hata var?", "image/png")]

    # Test GeminiProvider.analyze_image with MockTransport
    captured_gemini: list[dict[str, Any]] = []

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        captured_gemini.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "VS Code penceresi açık."}]}}]},
        )

    gem = GeminiProvider(api_key="test-key", transport=httpx.MockTransport(gemini_handler))
    gem_out = await gem.analyze_image("Ekranda ne var?", "QUJD", mime_type="image/png")
    assert gem_out == "VS Code penceresi açık."
    inline = captured_gemini[0]["contents"][0]["parts"][1]["inlineData"]
    assert inline == {"mimeType": "image/png", "data": "QUJD"}

    # Test OllamaProvider.analyze_image (404 missing model + 200 success)
    def ollama_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if body["model"] == "missing-vision":
            return httpx.Response(404, json={"error": "model not found"})
        assert body["messages"][1]["images"] == ["QUJD"]
        return httpx.Response(200, json={"message": {"content": "Masaüstü görünüyor."}})

    oll_missing = OllamaProvider(
        vision_model="missing-vision",
        transport=httpx.MockTransport(ollama_handler),
    )
    hint = await oll_missing.analyze_image("Ne var?", "QUJD")
    assert "ollama pull missing-vision" in hint

    oll_ok = OllamaProvider(
        vision_model="llama3.2-vision",
        transport=httpx.MockTransport(ollama_handler),
    )
    assert await oll_ok.analyze_image("Ne var?", "QUJD") == "Masaüstü görünüyor."


async def test_google_workspace_fallback_mocked_briefing_and_agent_flow(
    sample_schemas: list[dict[str, Any]],
    tmp_path: Path,
) -> None:
    # 1) Graceful unconnected fallback
    unconnected = GoogleWorkspaceClient(config_dir=tmp_path)
    assert unconnected.is_connected() is False
    mail_unconn = await unconnected.list_messages()
    assert mail_unconn["connected"] is False
    assert "--connect-google" in mail_unconn["setup_hint"]

    # 2) Connected with valid token & mocked Gmail/Calendar REST API
    (tmp_path / "google_token.json").write_text(
        json.dumps(
            {
                "access_token": "tok-123",
                "refresh_token": "ref-123",
                "expires_at": time.time() + 3600,
            }
        ),
        encoding="utf-8",
    )

    def google_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/messages") or "/messages?" in url:
            return httpx.Response(200, json={"messages": [{"id": "m1"}]})
        if "/messages/m1" in url:
            return httpx.Response(
                200,
                json={
                    "snippet": "Proje toplantısı 14:00'e alındı.",
                    "payload": {
                        "headers": [
                            {"name": "From", "value": "Danışman <hoca@example.edu>"},
                            {"name": "Subject", "value": "Bitirme Projesi"},
                            {"name": "Date", "value": "Fri, 4 Dec 2026 09:00:00 +0300"},
                        ]
                    },
                },
            )
        if "/calendars/primary/events" in url:
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "summary": "Bitirme Toplantısı",
                            "start": {"dateTime": "2026-12-04T14:00:00+03:00"},
                            "end": {"dateTime": "2026-12-04T15:00:00+03:00"},
                        }
                    ]
                },
            )
        return httpx.Response(404)

    gclient = GoogleWorkspaceClient(
        config_dir=tmp_path,
        transport=httpx.MockTransport(google_handler),
    )
    mem = MemoryStore(tmp_path / "memory.db")
    mem.save("Sunum slaytlarını güncelle", kind="task", title="Slayt")

    core = _VisionCoreStub(sample_schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(
                tool_calls=[
                    ToolCall(id="g1", name="google__daily_briefing", arguments={"days": 1})
                ]
            ),
            LLMResponse(
                text="Bugün saat 14:00'te Bitirme Toplantın var. Danışmanından yeni bir mail ve açık bir slayt görevin bulunuyor."
            ),
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"), memory=mem, google=gclient)
    await agent.start()

    reply = await agent.handle("Sabah özetimi oku")
    assert "Bitirme Toplantın" in reply
    brief_data = provider.recorded_tool_results[0][0][1]["data"]
    assert brief_data["calendar"]["count"] == 1
    assert brief_data["mail"]["messages"][0]["subject"] == "Bitirme Projesi"
    assert len(brief_data["open_notes_and_tasks"]) == 1
