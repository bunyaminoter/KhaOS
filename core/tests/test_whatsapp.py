"""Tests for WhatsApp contact management and confirmed message sending."""

from __future__ import annotations

import pytest

from khaos_core.actions.context import ActionContext, create_fake_context
from khaos_core.actions.registry import ActionRegistry
from khaos_core.actions.whatsapp import normalize_phone
from khaos_core.backends.system_win import WindowsSystemBackend, _matches_process_name
from khaos_core.backends.whatsapp_uia import _draft_action, _paste, _read_draft
from khaos_core.config import Settings, load_settings
from khaos_core.server.app import create_app


def test_normalize_phone_turkish_and_invalid() -> None:
    assert normalize_phone("0555 123 45 67") == "905551234567"
    assert normalize_phone("5551234567") == "905551234567"
    assert normalize_phone("+90 (555) 123-45-67") == "905551234567"
    with pytest.raises(ValueError):
        normalize_phone("123")


def test_whatsapp_uri_does_not_append_to_existing_draft(monkeypatch) -> None:
    opened = []
    monkeypatch.setattr("os.startfile", opened.append)
    WindowsSystemBackend().open_whatsapp_chat("905551112233", "Naber?")
    assert opened == ["whatsapp://send?phone=905551112233"]


def test_whatsapp_draft_policy_preserves_user_text() -> None:
    assert _draft_action("", "Naber?") == "fill"
    assert _draft_action("\r\n", "Naber?") == "fill"
    assert _draft_action("Naber?", "Naber?") == "use_existing"
    assert _draft_action("Naber?\r\n", "Naber?") == "use_existing"
    with pytest.raises(RuntimeError, match="farklı bir taslak"):
        _draft_action("Önceden yazdığım mesaj", "Naber?")


def test_whatsapp_paste_keeps_text_during_ctrl_v_then_restores_clipboard() -> None:
    seen_on_ctrl_v: list[str] = []

    class Clipboard:
        value = "eski pano"

        def get_clipboard(self) -> str:
            return self.value

        def set_clipboard(self, val: str) -> None:
            self.value = val

    class Keyboard:
        def __init__(self, cb: Clipboard) -> None:
            self._cb = cb

        def hotkey(self, keys: list[str]) -> None:
            if keys == ["ctrl", "v"]:
                seen_on_ctrl_v.append(self._cb.value)

    cb = Clipboard()
    _paste(cb, Keyboard(cb), "Merhaba Ayşe!", settle_s=0.01)
    assert seen_on_ctrl_v == ["Merhaba Ayşe!"]
    assert cb.value == "eski pano"


def test_whatsapp_draft_read_restores_clipboard() -> None:
    class Clipboard:
        value = "önceden kopyalanan"

        def get_clipboard(self):
            return self.value

        def set_clipboard(self, value):
            self.value = value

    class Keyboard:
        def __init__(self, clipboard):
            self.clipboard = clipboard

        def hotkey(self, keys):
            if keys == ["ctrl", "c"]:
                self.clipboard.value = "Naber?"

    clipboard = Clipboard()
    assert _read_draft(clipboard, Keyboard(clipboard)) == "Naber?"
    assert clipboard.value == "önceden kopyalanan"


async def test_whatsapp_contacts_and_send_message_flow(
    registry: ActionRegistry,
    fake_ctx: ActionContext,
) -> None:
    save_res = await registry.dispatch(
        fake_ctx,
        "whatsapp.contact_save",
        {"name": "Abim", "phone": "05551112233"},
    )
    assert save_res.ok and save_res.data == {
        "name": "abim",
        "phone": "905551112233",
        "saved": True,
    }
    assert load_settings().contacts["abim"] == "905551234567" if False else load_settings().contacts["abim"] == "905551112233"

    list_res = await registry.dispatch(fake_ctx, "whatsapp.contacts_list")
    assert list_res.ok and list_res.data == {
        "contacts": [{"name": "abim", "phone": "905551112233"}]
    }

    unconfirmed = await registry.dispatch(
        fake_ctx,
        "whatsapp.send_message",
        {"contact": "Abim", "text": "nasılsın", "auto_send_delay_s": 0.0},
    )
    assert not unconfirmed.ok
    assert unconfirmed.error and unconfirmed.error.code == "confirmation_required"

    confirmed = await registry.dispatch(
        fake_ctx,
        "whatsapp.send_message",
        {"contact": "Abim", "text": "nasılsın", "confirm": True, "auto_send_delay_s": 0.0},
    )
    assert confirmed.ok
    assert confirmed.data["sent"] is True and confirmed.data["verified"] is True
    assert ("send_whatsapp_message", ("905551112233", "nasılsın")) in fake_ctx.system.calls


async def test_whatsapp_unknown_contact_raises_invalid_params(
    registry: ActionRegistry,
    fake_ctx: ActionContext,
) -> None:
    res = await registry.dispatch(
        fake_ctx,
        "whatsapp.send_message",
        {
            "contact": "Tanımsız Kişi",
            "text": "selam",
            "confirm": True,
            "auto_send_delay_s": 0.0,
            "allow_search_fallback": False,
        },
    )
    assert not res.ok
    assert res.error and res.error.code == "invalid_params"


async def test_whatsapp_unverified_submission_is_not_api_success(
    registry: ActionRegistry, fake_ctx: ActionContext, monkeypatch,
) -> None:
    fake_ctx.settings.contacts["annem"] = "905551112233"
    monkeypatch.setattr(fake_ctx.system, "send_whatsapp_message", lambda *args, **kwargs: {
        "sent": False, "verified": False, "method": "whatsapp_uia",
    })
    res = await registry.dispatch(fake_ctx, "whatsapp.send_message", {
        "contact": "annem", "text": "merhaba", "confirm": True,
    })
    assert not res.ok and res.error.code == "unverified"
    assert "doğrulanamadı" in res.error.message


async def test_whatsapp_contacts_sync_merges_skips_and_replaces(
    registry: ActionRegistry,
    fake_ctx: ActionContext,
) -> None:
    await registry.dispatch(
        fake_ctx,
        "whatsapp.contact_save",
        {"name": "Annem", "phone": "05550000001"},
    )

    sync_res = await registry.dispatch(
        fake_ctx,
        "whatsapp.contacts_sync",
        {
            "contacts": {
                "Çağrı Yılmaz": "0555 222 33 44",
                "Acil": "112",
                "": "05559998877",
            }
        },
    )
    assert sync_res.ok and sync_res.data == {"imported": 1, "skipped": 2, "total": 2}
    saved = load_settings().contacts
    assert saved["annem"] == "905550000001"
    assert saved["çağrı yılmaz"] == "905552223344"

    replace_res = await registry.dispatch(
        fake_ctx,
        "whatsapp.contacts_sync",
        {"contacts": {"Abim": "+90 555 333 44 55"}, "replace": True},
    )
    assert replace_res.ok and replace_res.data == {"imported": 1, "skipped": 0, "total": 1}
    assert load_settings().contacts == {"abim": "905553334455"}


async def test_whatsapp_partial_and_turkish_folded_lookup(
    registry: ActionRegistry,
    fake_ctx: ActionContext,
) -> None:
    await registry.dispatch(
        fake_ctx,
        "whatsapp.contacts_sync",
        {
            "contacts": {
                "Çağrı Yılmaz": "05552223344",
                "Ahmet Yılmaz": "05551110001",
                "Ahmet Demir": "05551110002",
            }
        },
    )

    cagri = await registry.dispatch(
        fake_ctx,
        "whatsapp.send_message",
        {"contact": "cagri", "text": "merhaba", "confirm": True, "auto_send_delay_s": 0.0},
    )
    assert cagri.ok
    assert cagri.data["matched_contact"] == "çağrı yılmaz"
    assert ("send_whatsapp_message", ("905552223344", "merhaba")) in fake_ctx.system.calls

    ambiguous = await registry.dispatch(
        fake_ctx,
        "whatsapp.send_message",
        {"contact": "ahmet", "text": "selam", "confirm": True, "auto_send_delay_s": 0.0},
    )
    assert not ambiguous.ok
    assert ambiguous.error and ambiguous.error.code == "invalid_params"
    assert "birden fazla kişi" in ambiguous.error.message


async def test_whatsapp_unknown_name_does_not_send_to_unverified_search_result(
    registry: ActionRegistry,
    fake_ctx: ActionContext,
) -> None:
    res = await registry.dispatch(
        fake_ctx,
        "whatsapp.send_message",
        {"contact": "Abim", "text": "Nasılsın abi?", "confirm": True, "auto_send_delay_s": 0.0},
    )
    assert not res.ok and res.error.code == "invalid_params"
    assert fake_ctx.system.calls == []
    assert fake_ctx.input.calls == []


async def test_whatsapp_unknown_name_stays_safe_even_with_explicit_fallback(
    registry: ActionRegistry,
    fake_ctx: ActionContext,
) -> None:
    fake_ctx.system.windows.append({"title": "WhatsApp", "process": "WhatsApp.exe", "pid": 9001})

    res = await registry.dispatch(
        fake_ctx,
        "whatsapp.send_message",
        {"contact": "Aile Grubu", "text": "Akşama geliyorum", "confirm": True, "auto_send_delay_s": 0.0, "allow_search_fallback": True},
    )
    assert not res.ok and res.error.code == "invalid_params"
    assert fake_ctx.input.calls == []


def test_matches_process_name_handles_store_suffix() -> None:
    assert _matches_process_name("WhatsApp.Root.exe", "WhatsApp.exe") is True
    assert _matches_process_name("WhatsApp.exe", "WhatsApp.exe") is True
    assert _matches_process_name("Coder.exe", "Code.exe") is False
    assert _matches_process_name("notepad.exe", "notepad.exe") is True


def test_windows_system_backend_exposes_all_methods() -> None:
    expected = (
        "get_stats",
        "open_app",
        "close_app",
        "open_url",
        "get_active_window",
        "list_windows",
        "focus_window",
        "get_clipboard",
        "set_clipboard",
        "open_whatsapp_chat",
        "send_whatsapp_message",
    )
    for name in expected:
        assert hasattr(WindowsSystemBackend, name), f"Missing method: {name}"


def test_core_status_endpoint_reports_counts_and_clients(tmp_config_dir) -> None:
    from fastapi.testclient import TestClient

    settings = Settings(host="127.0.0.1", ws_port=0, udp_port=0, token="tok-status")
    settings.contacts["abim"] = "905551112233"
    ctx = create_fake_context(settings)
    app = create_app(settings=settings, ctx=ctx, start_udp=False)

    with TestClient(app) as client:
        unauth = client.get("/status")
        assert unauth.status_code == 401

        res = client.get("/status", headers={"X-KhaOS-Token": "tok-status"})
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "ok"
        assert body["actions_count"] == 43
        assert body["contacts_count"] == 1
        assert body["clients"] == []
