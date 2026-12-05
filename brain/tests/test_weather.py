"""Tests for Open-Meteo weather integration, Groq tool routing, and Agent weather handling."""

from __future__ import annotations

import json
from typing import Any

import httpx

from khaos_brain.agent import Agent
from khaos_brain.config import BrainSettings
from khaos_brain.integrations.weather import WeatherClient, wmo_to_turkish
from khaos_brain.llm.base import Conversation, LLMProvider, LLMResponse, ToolCall
from khaos_brain.llm.groq import select_tools_for_turn
from khaos_brain.tools import ToolSpec


def _sample_forecast_payload() -> dict[str, Any]:
    return {
        "current": {
            "temperature_2m": 12.4,
            "apparent_temperature": 10.1,
            "relative_humidity_2m": 78,
            "wind_speed_10m": 18.2,
            "weather_code": 61,
            "is_day": 1,
        },
        "daily": {
            "time": ["2026-12-05", "2026-12-06", "2026-12-07"],
            "weather_code": [61, 80, 0],
            "temperature_2m_max": [14.2, 11.4, 15.8],
            "temperature_2m_min": [8.1, 5.9, 7.0],
            "precipitation_probability_max": [80, 70, 5],
        },
    }


def test_wmo_to_turkish_maps_key_conditions() -> None:
    assert wmo_to_turkish(0, is_day=True) == ("Açık", "sun")
    assert wmo_to_turkish(0, is_day=False) == ("Açık", "moon")
    assert wmo_to_turkish(61) == ("Yağmurlu", "rain")
    assert wmo_to_turkish(73) == ("Kar yağışlı", "snow")
    assert wmo_to_turkish(95) == ("Gök gürültülü sağanak", "storm")


async def test_weather_client_forecast_cache_and_geocoding() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if "geocoding-api.open-meteo.com" in str(request.url):
            return httpx.Response(
                200,
                json={"results": [{"name": "Londra", "latitude": 51.5072, "longitude": -0.1276}]},
            )
        return httpx.Response(200, json=_sample_forecast_payload())

    transport = httpx.MockTransport(handler)
    client = WeatherClient(default_city="İstanbul", transport=transport, cache_ttl_s=600.0)

    # Built-in Turkish city skips geocoding HTTP call and caches forecast
    res1 = await client.get_forecast("İstanbul", days=3)
    res2 = await client.get_forecast("istanbul", days=3)
    assert len(calls) == 1
    assert res1["city"] == "İstanbul"
    assert res1["current"]["condition"] == "Yağmurlu"
    assert res1["current"]["temp_c"] == 12.4
    assert res1["daily"][0]["day_label"] == "Bugün"
    assert res1["daily"][1]["day_label"] == "Yarın"
    assert "yağmurlu" in res1["summary_today"].lower()
    assert "sağanak yağışlı" in res1["summary_tomorrow"].lower()
    assert res2["summary_today"] == res1["summary_today"]

    # Non-table city falls back to Open-Meteo Geocoding API
    london = await client.get_forecast("London", days=3)
    assert london["city"] == "Londra"
    assert len(calls) == 3  # 1 geocode + 1 forecast


def test_groq_tool_filter_includes_weather_on_turkish_weather_queries() -> None:
    all_tools = [
        {"function": {"name": "apps__open"}},
        {"function": {"name": "apps__close"}},
        {"function": {"name": "web__search"}},
        {"function": {"name": "web__youtube_play"}},
        {"function": {"name": "web__open_url"}},
        {"function": {"name": "whatsapp__send_message"}},
        {"function": {"name": "whatsapp__contacts_list"}},
        {"function": {"name": "volume__set"}},
        {"function": {"name": "volume__get"}},
        {"function": {"name": "media__stop"}},
        {"function": {"name": "memory__save"}},
        {"function": {"name": "vision__analyze_screen"}},
        {"function": {"name": "weather__get"}},
    ]
    selected = select_tools_for_turn("Yarın hava nasıl olacak yağmur var mı?", all_tools)
    names = {t["function"]["name"] for t in selected}
    assert "weather__get" in names


async def test_agent_executes_weather_get_today_and_tomorrow(tmp_path, monkeypatch) -> None:
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "brain.json").write_text(json.dumps({"weather_city": "Ankara"}), encoding="utf-8")
    monkeypatch.setenv("KHAOS_CONFIG_DIR", str(cfg_dir))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_sample_forecast_payload())

    weather_client = WeatherClient(default_city="İstanbul", transport=httpx.MockTransport(handler))

    class _FakeCore:
        async def list_actions(self) -> list[dict[str, Any]]:
            return []

        async def call(self, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            return {"ok": True, "data": {}}

    class _WeatherConv(Conversation):
        def __init__(self) -> None:
            self._turns: list[str] = []
            self._tool_results: list[tuple[ToolCall, dict[str, Any]]] = []
            self._did_call = False

        def add_user(self, text: str) -> None:
            self._turns.append(text)
            self._did_call = False
            self._tool_results = []

        async def generate(self) -> LLMResponse:
            last = self._turns[-1]
            if not self._did_call:
                self._did_call = True
                day = "tomorrow" if "yarın" in last.lower() else "today"
                return LLMResponse(
                    text=None,
                    tool_calls=[ToolCall(id="w1", name="weather__get", arguments={"day": day})],
                )
            data = self._tool_results[0][1]["data"]
            return LLMResponse(
                text=data["summary_tomorrow"] if data["requested_day"] == "tomorrow" else data["summary_today"],
                tool_calls=[],
            )

        def add_tool_results(self, results: list[tuple[ToolCall, dict[str, Any]]]) -> None:
            self._tool_results = results

        def trim(self, max_turns: int) -> None:
            return None

    class _WeatherProvider(LLMProvider):
        def new_conversation(self, system_prompt: str, tools: list[ToolSpec]) -> Conversation:
            return _WeatherConv()

    agent = Agent(
        _FakeCore(),
        _WeatherProvider(),
        BrainSettings(memory_enabled=False),
        weather=weather_client,
    )
    await agent.start()

    today_reply = await agent.handle("Bugün hava nasıl?")
    assert "Ankara" in today_reply
    assert "yağmurlu" in today_reply.lower()

    tomorrow_reply = await agent.handle("Yarın hava nasıl olacak?")
    assert "Ankara" in tomorrow_reply
    assert "yarın" in tomorrow_reply.lower()
