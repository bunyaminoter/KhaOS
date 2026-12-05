"""Tests for Agent tool-calling loop, Turkish confirmation flow, and safety."""

from __future__ import annotations

from typing import Any

from khaos_brain.agent import Agent, clean_spoken_reply, turkish_lower
from khaos_brain.config import BrainSettings
from khaos_brain.llm.base import LLMResponse, ToolCall
from khaos_brain.llm.fake import FakeLLMProvider


class FakeCoreBridge:
    """In-memory Core double recording dispatched actions."""

    def __init__(self, schemas: list[dict[str, Any]]) -> None:
        self.schemas = schemas
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_actions(self) -> list[dict[str, Any]]:
        return self.schemas

    async def call(self, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = dict(params or {})
        self.calls.append((name, payload))
        if name == "whatsapp.send_message":
            return {"ok": True, "data": {"sent": True, "verified": True}}
        if name == "web.youtube_play":
            return {"ok": True, "data": {"method": "direct_video"}}
        return {"ok": True, "data": {"called": name, **payload}}


def test_turkish_lower() -> None:
    assert turkish_lower("EVET İPTAL IŞIK") == "evet iptal ışık"


async def test_agent_executes_tool_call_and_returns_reply(sample_schemas) -> None:
    core = FakeCoreBridge(sample_schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(
                tool_calls=[ToolCall(id="1", name="volume__set", arguments={"level": 30})]
            ),
            LLMResponse(text="Ses seviyesi yüzde otuz yapıldı."),
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    reply = await agent.handle("sesi yüzde otuz yap")
    assert reply == "Ses seviyesi yüzde otuz yapıldı."
    assert core.calls == [("volume.set", {"level": 30})]
    assert len(provider.recorded_tool_results) == 1
    assert provider.recorded_tool_results[0][0][1]["ok"] is True


async def test_agent_direct_text_without_tool_call(sample_schemas) -> None:
    core = FakeCoreBridge(sample_schemas)
    provider = FakeLLMProvider([LLMResponse(text="Merhaba, nasıl yardımcı olabilirim?")])
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    reply = await agent.handle("merhaba")
    assert reply == "Merhaba, nasıl yardımcı olabilirim?"
    assert core.calls == []


async def test_agent_dangerous_action_requires_user_confirmation_and_strips_llm_confirm(
    sample_schemas,
) -> None:
    core = FakeCoreBridge(sample_schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="1",
                        name="system__shutdown",
                        arguments={"confirm": True, "delay_s": 10},
                    )
                ]
            ),
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    prompt = await agent.handle("bilgisayarı kapat")
    assert "Onaylıyor musun?" in prompt
    assert core.calls == []

    # Confirm in Turkish with uppercase dotted/dotless characters
    result = await agent.handle("EVET")
    assert "başlatıldı" in result
    assert core.calls == [("system.shutdown", {"delay_s": 10, "confirm": True})]


async def test_agent_dangerous_action_rejected(sample_schemas) -> None:
    core = FakeCoreBridge(sample_schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(
                tool_calls=[
                    ToolCall(id="1", name="apps__close", arguments={"name": "chrome"})
                ]
            )
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    prompt = await agent.handle("chrome'u kapat")
    assert "chrome" in prompt
    assert core.calls == []

    reply = await agent.handle("hayır")
    assert reply == "İptal edildi."
    assert core.calls == []


async def test_agent_unknown_tool_reports_error_to_llm(sample_schemas) -> None:
    core = FakeCoreBridge(sample_schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(tool_calls=[ToolCall(id="1", name="nonexistent__do", arguments={})]),
            LLMResponse(text="Böyle bir aracım yok."),
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    reply = await agent.handle("bunu yap")
    assert reply == "İşlem başarısız oldu: Unknown action: nonexistent.do"
    assert core.calls == []
    recorded_result = provider.recorded_tool_results[0][0][1]
    assert recorded_result["ok"] is False
    assert recorded_result["error"]["code"] == "unknown_action"


async def test_agent_stops_at_max_tool_rounds(sample_schemas) -> None:
    core = FakeCoreBridge(sample_schemas)
    loop_responses = [
        LLMResponse(tool_calls=[ToolCall(id=str(i), name="system__stats", arguments={})])
        for i in range(5)
    ]
    provider = FakeLLMProvider(loop_responses)
    settings = BrainSettings(provider="fake", max_tool_rounds=2, history_turns=4)
    agent = Agent(core, provider, settings)
    await agent.start()

    reply = await agent.handle("durumu kontrol et")
    assert reply == "İsteği tamamlayamadım."
    assert len(core.calls) == 2
    assert provider.conversations[0].trim_calls == [4]


async def test_agent_whatsapp_confirmation_and_empty_reply(sample_schemas) -> None:
    schemas = [
        *sample_schemas,
        {
            "name": "whatsapp.send_message",
            "description": "Send a WhatsApp message.",
            "dangerous": True,
            "params_schema": {
                "type": "object",
                "properties": {
                    "contact": {"type": "string"},
                    "text": {"type": "string"},
                    "confirm": {"type": "boolean", "default": False},
                },
                "required": ["contact", "text"],
            },
        },
    ]
    core = FakeCoreBridge(schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(text=None, tool_calls=[]),
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="1",
                        name="whatsapp__send_message",
                        arguments={"contact": "abim", "text": "nasılsın"},
                    )
                ]
            ),
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    empty_reply = await agent.handle("anlaşılmaz şey")
    assert empty_reply == "Anlayamadım, tekrar söyler misin?"

    prompt = await agent.handle("abime nasılsın yaz")
    assert "abim kişisine 'nasılsın' WhatsApp mesajı gönderme" in prompt
    assert "Onaylıyor musun?" in prompt
    assert core.calls == []

    confirmed = await agent.handle("evet")
    assert "başlatıldı" in confirmed
    assert core.calls == [
        ("whatsapp.send_message", {"contact": "abim", "text": "nasılsın", "confirm": True})
    ]


async def test_agent_whatsapp_confirmation_and_empty_reply(sample_schemas) -> None:
    wa_schema = {
        "name": "whatsapp.send_message",
        "description": "Send a WhatsApp message.",
        "dangerous": True,
        "params_schema": {
            "type": "object",
            "properties": {
                "contact": {"type": "string"},
                "text": {"type": "string"},
                "confirm": {"type": "boolean", "default": False},
            },
            "required": ["contact", "text"],
        },
    }
    core = FakeCoreBridge([*sample_schemas, wa_schema])
    provider = FakeLLMProvider(
        [
            LLMResponse(text=""),
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="1",
                        name="whatsapp__send_message",
                        arguments={"contact": "Abim", "text": "nasılsın"},
                    )
                ]
            ),
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    empty_reply = await agent.handle("anlamsız")
    assert empty_reply == "Anlayamadım, tekrar söyler misin?"

    prompt = await agent.handle("Abim'e nasılsın yaz")
    assert "Abim" in prompt and "nasılsın" in prompt and "Onaylıyor musun?" in prompt
    assert core.calls == []

    done_msg = await agent.handle("Onay veriyorum.")
    assert done_msg == "Mesaj gönderildi."
    assert core.calls == [
        ("whatsapp.send_message", {"contact": "Abim", "text": "nasılsın", "confirm": True})
    ]


async def test_agent_pending_wake_override_and_zero_closed_count(sample_schemas) -> None:
    close_schema = {
        "name": "apps.close",
        "description": "Close an app.",
        "dangerous": True,
        "params_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "confirm": {"type": "boolean", "default": False},
            },
            "required": ["name"],
        },
    }

    class _ZeroCloseCore(FakeCoreBridge):
        async def call(self, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
            self.calls.append((name, dict(params or {})))
            if name == "apps.close":
                return {"ok": True, "data": {"name": (params or {}).get("name"), "closed_count": 0}}
            return {"ok": True, "data": {}}

    core = _ZeroCloseCore([*sample_schemas, close_schema])
    provider = FakeLLMProvider(
        [
            LLMResponse(tool_calls=[ToolCall(id="1", name="apps__close", arguments={"name": "masraf"})]),
            LLMResponse(tool_calls=[ToolCall(id="2", name="apps__close", arguments={"name": "whatsapp"})]),
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    first_prompt = await agent.handle("Masrafı kapat")
    assert "masraf" in first_prompt and "Onaylıyor musun?" in first_prompt
    assert core.calls == []

    # Saying a new wake command supersedes the pending confirmation instead of just cancelling.
    second_prompt = await agent.handle("Hey KhaOS, WhatsApp uygulamasını kapat.")
    assert "whatsapp" in second_prompt and "Onaylıyor musun?" in second_prompt
    assert core.calls == []

    closed_reply = await agent.handle("Evet.")
    assert closed_reply == "whatsapp açık görünmüyor."
    assert core.calls == [("apps.close", {"name": "whatsapp", "confirm": True})]


async def test_agent_blocks_hallucinated_youtube_url_and_redirects_to_youtube_play(
    sample_schemas,
) -> None:
    web_schemas = [
        *sample_schemas,
        {
            "name": "web.open_url",
            "description": "Open URL.",
            "dangerous": False,
            "params_schema": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
        {
            "name": "web.youtube_play",
            "description": "Play video on YouTube.",
            "dangerous": False,
            "params_schema": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    ]
    core = FakeCoreBridge(web_schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="1",
                        name="web__open_url",
                        arguments={"url": "https://www.youtube.com/watch?v=4p5x4k2a68M"},
                    )
                ]
            ),
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="2",
                        name="web__youtube_play",
                        arguments={"query": "seni dert etmeler"},
                    )
                ]
            ),
            LLMResponse(text="Seni Dert Etmeler açıldı."),
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    reply = await agent.handle("YouTube'da seni dert etmeler şarkısını aç")
    assert reply == "Video bağlantısı açıldı."
    assert core.calls == [("web.youtube_play", {"query": "seni dert etmeler"})]


async def test_agent_recovers_bare_tool_name_text_reply(sample_schemas) -> None:
    media_schemas = [
        *sample_schemas,
        {
            "name": "media.stop",
            "description": "Pause media.",
            "dangerous": False,
            "params_schema": {"type": "object", "properties": {}},
        },
    ]
    core = FakeCoreBridge(media_schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(text="media__stop", tool_calls=[]),
            LLMResponse(text="Müzik durduruldu."),
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    reply = await agent.handle("Çalan müziği durdur.")
    assert reply == "Müzik durduruldu."
    assert core.calls == [("media.stop", {})]


def test_clean_spoken_reply_strips_urls_markdown_and_filler() -> None:
    verbose = (
        '"bana yalan söylediler" adlı şarkısı için YouTube\'daki ilk bulduğunuz video açıldı. '
        "Videonun adresi: [YouTube'da açılan video](https://www.youtube.com/watch?v=ksQUyo8R1ms)"
    )
    cleaned = clean_spoken_reply(verbose)
    assert "http" not in cleaned
    assert "Videonun adresi" not in cleaned
    assert "video açıldı" in cleaned

    assert (
        clean_spoken_reply("Müzik açıldı. Başka bir şey yapmak ister misiniz?")
        == "Müzik açıldı."
    )
    assert (
        clean_spoken_reply("Merhaba, nasıl yardımcı olabilirim?")
        == "Merhaba, nasıl yardımcı olabilirim?"
    )


async def test_agent_recovers_parameterized_text_tool_calls(sample_schemas) -> None:
    schemas = [
        *sample_schemas,
        {
            "name": "whatsapp.send_message",
            "description": "Send WhatsApp message.",
            "dangerous": True,
            "params_schema": {
                "type": "object",
                "properties": {
                    "contact": {"type": "string"},
                    "text": {"type": "string"},
                    "confirm": {"type": "boolean", "default": False},
                },
                "required": ["contact", "text"],
            },
        },
        {
            "name": "web.youtube_play",
            "description": "Play YouTube video.",
            "dangerous": False,
            "params_schema": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    ]

    # 1) Text "whatsapp__send_message {...}" must trigger confirmation prompt
    core1 = FakeCoreBridge(schemas)
    prov1 = FakeLLMProvider(
        [
            LLMResponse(
                text='whatsapp__send_message {"contact": "annem", "text": "Nasılsın?"}',
                tool_calls=[],
            )
        ]
    )
    agent1 = Agent(core1, prov1, BrainSettings(provider="fake"))
    await agent1.start()
    prompt = await agent1.handle("WhatsApp'tan anneme nasılsın yaz")
    assert "annem" in prompt and "Nasılsın?" in prompt and "Onaylıyor musun?" in prompt
    assert core1.calls == []
    done = await agent1.handle("Evet")
    assert done == "Mesaj gönderildi."
    assert core1.calls == [
        ("whatsapp.send_message", {"contact": "annem", "text": "Nasılsın?", "confirm": True})
    ]

    # 2) Text "apps__close {...}" must trigger confirmation prompt
    core2 = FakeCoreBridge(schemas)
    prov2 = FakeLLMProvider([LLMResponse(text='apps__close {"name": "Spotify"}', tool_calls=[])])
    agent2 = Agent(core2, prov2, BrainSettings(provider="fake"))
    await agent2.start()
    close_prompt = await agent2.handle("Spotify kapat")
    assert "Spotify" in close_prompt and "Onaylıyor musun?" in close_prompt

    # 3) Text "web__youtube_play({...})" must execute tool call
    core3 = FakeCoreBridge(schemas)
    prov3 = FakeLLMProvider(
        [
            LLMResponse(text='web__youtube_play({"query": "seni dert etmeler"})', tool_calls=[]),
            LLMResponse(text="Müzik açıldı."),
        ]
    )
    agent3 = Agent(core3, prov3, BrainSettings(provider="fake"))
    await agent3.start()
    yt_reply = await agent3.handle("YouTube'da seni dert etmeler aç")
    assert yt_reply == "Video bağlantısı açıldı."
    assert core3.calls == [("web.youtube_play", {"query": "seni dert etmeler"})]


async def test_agent_ignores_tts_prompt_echo_and_keeps_pending_confirmation(sample_schemas) -> None:
    schemas = [
        *sample_schemas,
        {
            "name": "whatsapp.send_message",
            "description": "Send a WhatsApp message.",
            "dangerous": True,
            "params_schema": {
                "type": "object",
                "properties": {
                    "contact": {"type": "string"},
                    "text": {"type": "string"},
                    "confirm": {"type": "boolean", "default": False},
                },
                "required": ["contact", "text"],
            },
        },
    ]
    core = FakeCoreBridge(schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="1",
                        name="whatsapp__send_message",
                        arguments={"contact": "abim", "text": "merhaba"},
                    )
                ]
            )
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    prompt = await agent.handle("WhatsApp'tan abime merhaba yaz")
    assert "Onaylıyor musun?" in prompt
    assert agent.has_pending_confirmation

    # Simulates PC speaker echo of the confirmation prompt picked up by STT
    echo_reply = await agent.handle("Abin kişisine merhaba WhatsApp mesajı gönderme işlemi yapılacak.")
    assert echo_reply == ""
    assert agent.has_pending_confirmation
    assert core.calls == []

    # User's actual approval shortly after must still execute the pending action
    confirm_reply = await agent.handle("Onaylıyorum.")
    assert confirm_reply == "Mesaj gönderildi."
    assert not agent.has_pending_confirmation
    assert core.calls == [
        ("whatsapp.send_message", {"contact": "abim", "text": "merhaba", "confirm": True})
    ]


async def test_agent_clears_history_between_commands_by_default(sample_schemas) -> None:
    core = FakeCoreBridge(sample_schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(tool_calls=[ToolCall(id="1", name="volume__get", arguments={})]),
            LLMResponse(text="Ses yüzde 50."),
        ]
    )
    agent = Agent(core, provider, BrainSettings())  # Default BrainSettings has history_turns=0
    await agent.start()

    reply = await agent.handle("Ses kaç?")
    assert reply == "İşlem başarısız oldu: Unknown action: volume.get"
    assert provider.conversations[0].trim_calls == [0]


async def test_agent_retries_when_llm_claims_action_without_tool_call(sample_schemas) -> None:
    schemas = [
        *sample_schemas,
        {
            "name": "web.youtube_play",
            "description": "Play YouTube video.",
            "dangerous": False,
            "params_schema": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    ]
    core = FakeCoreBridge(schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(text="Başlarım senin şarkısını YouTube'da açılıyor.", tool_calls=[]),
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="1",
                        name="web__youtube_play",
                        arguments={"query": "inadım olmadan"},
                    )
                ]
            ),
            LLMResponse(text="Müzik açıldı."),
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    reply = await agent.handle("YouTube'da inadım olmadan şarkısını aç.")
    assert reply == "Video bağlantısı açıldı."
    assert core.calls == [("web.youtube_play", {"query": "inadım olmadan"})]
    assert provider.recorded_users[-1] == (
        "Hiçbir araç çağırmadın. İşlem yaptığını uydurma; şimdi ilgili aracı tool call olarak çağır."
    )


async def test_bare_youtube_opens_homepage_without_video_guess(sample_schemas) -> None:
    core = FakeCoreBridge(sample_schemas)
    agent = Agent(core, FakeLLMProvider([]), BrainSettings(provider="fake"))
    assert await agent.handle("Hey KhaOS, YouTube'da aç.") == "YouTube açıldı."
    assert core.calls == [("apps.open", {"name": "youtube"})]


async def test_youtube_rejects_invented_query_and_success_claim(sample_schemas) -> None:
    schemas = [*sample_schemas, {
        "name": "web.youtube_play", "description": "Play video", "dangerous": False,
        "params_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
    }]
    core = FakeCoreBridge(schemas)
    provider = FakeLLMProvider([
        LLMResponse(tool_calls=[ToolCall(id="1", name="web__youtube_play", arguments={"query": "rastgele shorts"})]),
        LLMResponse(text="Video açıldı."),
    ])
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    reply = await agent.handle("YouTube'da şarkı aç")
    assert "bulunamadı" in reply
    assert core.calls == []


async def test_repeated_unexecuted_claim_is_not_reported_as_success(sample_schemas) -> None:
    core = FakeCoreBridge(sample_schemas)
    provider = FakeLLMProvider([LLMResponse(text="Ses ayarlandı."), LLMResponse(text="Ses ayarlandı.")])
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    assert await agent.handle("sesi ayarla") == "İşlemi gerçekleştiremedim."
    assert core.calls == []


async def test_generic_completion_without_action_is_rejected(sample_schemas) -> None:
    core = FakeCoreBridge(sample_schemas)
    provider = FakeLLMProvider([LLMResponse(text="İşlem tamamlandı."), LLMResponse(text="İşlem tamamlandı.")])
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    assert await agent.handle("sesi ayarla") == "İşlemi gerçekleştiremedim."


async def test_unverified_whatsapp_send_never_claims_success(sample_schemas) -> None:
    schemas = [*sample_schemas, {
        "name": "whatsapp.send_message", "description": "Send message", "dangerous": True,
        "params_schema": {"type": "object", "properties": {"contact": {"type": "string"}, "text": {"type": "string"}},
                          "required": ["contact", "text"]},
    }]
    class UnverifiedCore(FakeCoreBridge):
        async def call(self, name, params=None):
            self.calls.append((name, dict(params or {})))
            return {"ok": False, "error": {"code": "unverified", "message": "Mesajın gönderildiği doğrulanamadı."}}

    core = UnverifiedCore(schemas)
    provider = FakeLLMProvider([LLMResponse(tool_calls=[ToolCall(
        id="1", name="whatsapp__send_message", arguments={"contact": "annem", "text": "merhaba"}
    )])])
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    assert "Onaylıyor musun?" in await agent.handle("anneme merhaba gönder")
    assert "doğrulanamadı" in await agent.handle("evet")


async def test_agent_recovers_python_call_syntax_and_blocks_unknown_raw_tool_speech(sample_schemas) -> None:
    schemas = [
        *sample_schemas,
        {
            "name": "apps.open",
            "description": "Open app.",
            "dangerous": False,
            "params_schema": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    ]
    core = FakeCoreBridge(schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(text='apps__open("discord")', tool_calls=[]),
            LLMResponse(text="Discord açıldı."),
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()
    assert await agent.handle("Discord aç") == "Discord açıldı."
    assert core.calls == [("apps.open", {"name": "discord"})]

    # Unknown Python-like tool call (e.g. spotify__play("disco")) must never be spoken aloud
    core2 = FakeCoreBridge(sample_schemas)
    provider2 = FakeLLMProvider(
        [
            LLMResponse(text='spotify__play("disco")', tool_calls=[]),
            LLMResponse(text='spotify__play("disco")', tool_calls=[]),
        ]
    )
    agent2 = Agent(core2, provider2, BrainSettings(provider="fake"))
    await agent2.start()
    reply2 = await agent2.handle("Hey Khaos Disco")
    assert "spotify__play" not in reply2
    assert reply2 == "Anlayamadım, tekrar söyler misin?"


async def test_agent_handles_core_timeout_without_crashing_and_closes_youtube(sample_schemas) -> None:
    schemas = [
        *sample_schemas,
        {
            "name": "whatsapp.send_message",
            "description": "Send message",
            "dangerous": True,
            "params_schema": {
                "type": "object",
                "properties": {"contact": {"type": "string"}, "text": {"type": "string"}},
                "required": ["contact", "text"],
            },
        },
        {
            "name": "apps.open",
            "description": "Open app",
            "dangerous": False,
            "params_schema": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
        },
    ]

    class _TimingOutCore(FakeCoreBridge):
        async def call(self, name, params=None):
            if name == "whatsapp.send_message":
                raise TimeoutError()
            return await super().call(name, params)

    core = _TimingOutCore(schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="1",
                        name="whatsapp__send_message",
                        arguments={"contact": "ayşe", "text": "selam"},
                    )
                ]
            ),
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="2",
                        name="apps__open",
                        arguments={"name": "googlechrome"},
                    )
                ]
            ),
            LLMResponse(text="Google Chrome açıldı."),
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    assert "Onaylıyor musun?" in await agent.handle("Ayşe'ye selam yaz")
    err_reply = await agent.handle("Evet")
    assert err_reply.startswith("İşlem başarısız oldu:")

    assert await agent.handle("Google Chrome'u aç") == "Google Chrome açıldı."
    assert ("apps.open", {"name": "chrome"}) in core.calls

    assert await agent.handle("YouTube'u kapat") == "YouTube kapatıldı."
    assert ("window.focus", {"query": "youtube"}) in core.calls
    assert ("keyboard.hotkey", {"keys": ["ctrl", "w"]}) in core.calls


async def test_agent_checks_whatsapp_contact_and_message_before_asking_confirmation(sample_schemas) -> None:
    schemas = [
        *sample_schemas,
        {
            "name": "whatsapp.contacts_list",
            "description": "List contacts",
            "dangerous": False,
            "params_schema": {"type": "object", "properties": {}},
        },
        {
            "name": "whatsapp.send_message",
            "description": "Send message",
            "dangerous": True,
            "params_schema": {
                "type": "object",
                "properties": {"contact": {"type": "string"}, "text": {"type": "string"}},
                "required": ["contact", "text"],
            },
        },
    ]

    class _ContactsCore(FakeCoreBridge):
        async def call(self, name, params=None):
            if name == "whatsapp.contacts_list":
                return {
                    "ok": True,
                    "data": {
                        "contacts": [
                            {"name": "ayşe", "phone": "905551112233"},
                            {"name": "mehmet", "phone": "905554445566"},
                        ]
                    },
                }
            return await super().call(name, params)

    core = _ContactsCore(schemas)
    provider = FakeLLMProvider(
        [
            # 1) Unknown person "Güneyem" -> must NOT ask confirmation!
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="1",
                        name="whatsapp__send_message",
                        arguments={"contact": "Güneyem", "text": "Merhaba!"},
                    )
                ]
            ),
            # 2) Valid person "Ayşe", but user didn't give message body -> must ask what to write!
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="2",
                        name="whatsapp__send_message",
                        arguments={"contact": "Ayşe", "text": "Merhaba!"},
                    )
                ]
            ),
            # 3) Garbled app-close transcript -> must NOT trigger system.shutdown!
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="3",
                        name="system__shutdown",
                        arguments={"delay_s": 60},
                    )
                ]
            ),
            # 4) Valid person + explicit message -> asks confirmation cleanly!
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="4",
                        name="whatsapp__send_message",
                        arguments={"contact": "Ayşe", "text": "selam"},
                    )
                ]
            ),
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    r_unknown = await agent.handle("Güneyemine mesaj gönderebilir misin WhatsApp'tan?")
    assert "bulunamadı" in r_unknown
    assert "Onaylıyor musun?" not in r_unknown
    assert agent.has_pending_confirmation is False

    r_no_msg = await agent.handle("Ayşe'ye mesaj gönderebilir misin WhatsApp'tan?")
    assert "ne yazmamı istersin" in r_no_msg
    assert agent.has_pending_confirmation is False

    r_bad_shutdown = await agent.handle("diese Körle kapatsch")
    assert "Onaylıyor musun?" not in r_bad_shutdown
    assert agent.has_pending_confirmation is False

    r_ok = await agent.handle("WhatsApp'ta Ayşe'ye selam yaz")
    assert "ayşe kişisine 'selam'" in r_ok
    assert "Onaylıyor musun?" in r_ok
    assert agent.has_pending_confirmation is True


async def test_agent_blocks_brace_tool_syntax_and_cleans_google_search_and_close(sample_schemas) -> None:
    non_dangerous_close = [
        {**s, "dangerous": False} if s["name"] == "apps.close" else s
        for s in sample_schemas
    ]
    schemas = [
        *non_dangerous_close,
        {
            "name": "web.search",
            "description": "Web search",
            "dangerous": False,
            "params_schema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "engine": {"type": "string", "default": "google"},
                },
                "required": ["query"],
            },
        },
    ]
    core = FakeCoreBridge(schemas)
    provider = FakeLLMProvider(
        [
            LLMResponse(text="web__close_tab {}", tool_calls=[]),
            LLMResponse(text="web__close_tab {}", tool_calls=[]),
        ]
    )
    agent = Agent(core, provider, BrainSettings(provider="fake"))
    await agent.start()

    # 1) Hallucinated "web__close_tab {}" must NEVER be spoken aloud
    r_raw = await agent.handle("sekme kapat")
    assert "web__close_tab" not in r_raw
    assert r_raw == "Anlayamadım, tekrar söyler misin?"

    # 2) "Google'ı kapat." closes Chrome directly
    r_close = await agent.handle("Google'ı kapat.")
    assert r_close == "Chrome kapatıldı."
    assert ("apps.close", {"name": "chrome"}) in core.calls

    # 3) "Google'da diyot lazer araçtır." / "araştır" searches ONLY "diyot lazer"
    core.calls.clear()
    r_search1 = await agent.handle("Google'da diyot lazer araçtır.")
    assert "diyot lazer" in r_search1
    assert "araçtır" not in r_search1
    assert core.calls == [("web.search", {"query": "diyot lazer", "engine": "google"})]

    core.calls.clear()
    r_search2 = await agent.handle("Google'da diyot lazer araştır")
    assert core.calls == [("web.search", {"query": "diyot lazer", "engine": "google"})]


def test_fuzzy_whatsapp_contact_resolution() -> None:
    from khaos_brain.agent import _resolve_contact_local

    contacts = {"ezgi": "+15550000001", "abim": "+15550000002", "annem": "+15550000003"}
    assert _resolve_contact_local("izgi", contacts) == ("ezgi", "+15550000001")
    assert _resolve_contact_local("izgiye", contacts) == ("ezgi", "+15550000001")
    assert _resolve_contact_local("güneyem", contacts) is None


async def test_whatsapp_confirmation_is_fail_closed_when_contacts_lookup_fails(
    sample_schemas, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("KHAOS_CONFIG_DIR", str(tmp_path / "empty_cfg"))
    schemas = [
        *sample_schemas,
        {
            "name": "whatsapp.contacts_list",
            "description": "List contacts",
            "dangerous": False,
            "params_schema": {"type": "object", "properties": {}},
        },
        {
            "name": "whatsapp.send_message",
            "description": "Send message",
            "dangerous": True,
            "params_schema": {
                "type": "object",
                "properties": {"contact": {"type": "string"}, "text": {"type": "string"}},
                "required": ["contact", "text"],
            },
        },
    ]

    class _DisconnectedCore(FakeCoreBridge):
        async def call(self, name, params=None):
            if name == "whatsapp.contacts_list":
                raise ConnectionError("Core WebSocket closed")
            return await super().call(name, params)

    provider = FakeLLMProvider(
        [
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="1",
                        name="whatsapp__send_message",
                        arguments={"contact": "abi", "text": "nasılsın"},
                    )
                ]
            )
        ]
    )
    agent = Agent(_DisconnectedCore(schemas), provider, BrainSettings(provider="fake"))
    await agent.start()

    reply = await agent.handle("WhatsApp'ta abime nasılsın yaz")
    assert "Rehber doğrulanamadığı için" in reply
    assert "Onaylıyor musun?" not in reply
    assert agent.has_pending_confirmation is False


async def test_whatsapp_ambiguous_contact_blocked_and_abime_recovered(sample_schemas) -> None:
    schemas = [
        *sample_schemas,
        {
            "name": "whatsapp.contacts_list",
            "description": "List contacts",
            "dangerous": False,
            "params_schema": {"type": "object", "properties": {}},
        },
        {
            "name": "whatsapp.send_message",
            "description": "Send message",
            "dangerous": True,
            "params_schema": {
                "type": "object",
                "properties": {"contact": {"type": "string"}, "text": {"type": "string"}},
                "required": ["contact", "text"],
            },
        },
    ]

    class _MultiAbiCore(FakeCoreBridge):
        async def call(self, name, params=None):
            if name == "whatsapp.contacts_list":
                return {
                    "ok": True,
                    "data": {
                        "contacts": [
                            {"name": "abim", "phone": "+15550000010"},
                            {"name": "atilla abi", "phone": "+15550000011"},
                            {"name": "burak abi", "phone": "+15550000012"},
                        ]
                    },
                }
            return await super().call(name, params)

    provider = FakeLLMProvider(
        [
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="1",
                        name="whatsapp__send_message",
                        arguments={"contact": "abi", "text": "selam"},
                    )
                ]
            ),
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="2",
                        name="whatsapp__send_message",
                        arguments={"contact": "abi", "text": "nasılsın"},
                    )
                ]
            ),
        ]
    )
    agent = Agent(_MultiAbiCore(schemas), provider, BrainSettings(provider="fake"))
    await agent.start()

    # 1) User literally said "abi" -> ambiguous across abim/atilla abi/burak abi -> NO confirmation!
    ambig_reply = await agent.handle("WhatsApp'ta abi kişisine selam yaz")
    assert "birden fazla kişi var" in ambig_reply
    assert "Onaylıyor musun?" not in ambig_reply
    assert agent.has_pending_confirmation is False

    # 2) User said "abime" while LLM stripped to "abi" -> recovers unique "abim" and asks confirmation!
    ok_reply = await agent.handle("WhatsApp'ta abime nasılsın yaz")
    assert "abim kişisine 'nasılsın'" in ok_reply
    assert "Onaylıyor musun?" in ok_reply
    assert agent.has_pending_confirmation is True
