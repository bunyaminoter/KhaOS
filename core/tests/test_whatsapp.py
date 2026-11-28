"""Tests for WhatsApp contact management and confirmed message sending."""

from __future__ import annotations

import pytest

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionRegistry
from khaos_core.actions.whatsapp import normalize_phone
from khaos_core.backends.system_win import _matches_process_name
from khaos_core.config import load_settings


def test_normalize_phone_turkish_and_invalid() -> None:
    assert normalize_phone("0555 123 45 67") == "905551234567"
    assert normalize_phone("5551234567") == "905551234567"
    assert normalize_phone("+90 (555) 123-45-67") == "905551234567"
    with pytest.raises(ValueError):
        normalize_phone("123")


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
    assert ("open_whatsapp_chat", ("905551112233", "nasılsın")) in fake_ctx.system.calls
    assert ("press", ("enter",)) in fake_ctx.input.calls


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
    assert ("open_whatsapp_chat", ("905552223344", "merhaba")) in fake_ctx.system.calls

    ambiguous = await registry.dispatch(
        fake_ctx,
        "whatsapp.send_message",
        {"contact": "ahmet", "text": "selam", "confirm": True, "auto_send_delay_s": 0.0},
    )
    assert not ambiguous.ok
    assert ambiguous.error and ambiguous.error.code == "invalid_params"
    assert "birden fazla kişi" in ambiguous.error.message


async def test_whatsapp_search_fallback_when_closed_launches_and_restores_clipboard(
    registry: ActionRegistry,
    fake_ctx: ActionContext,
) -> None:
    res = await registry.dispatch(
        fake_ctx,
        "whatsapp.send_message",
        {"contact": "Abim", "text": "Nasılsın abi?", "confirm": True, "auto_send_delay_s": 0.0},
    )
    assert res.ok and res.data == {"sent": True, "contact": "Abim", "method": "whatsapp_search"}
    assert ("open_app", ("whatsapp:",)) in fake_ctx.system.calls
    assert fake_ctx.system.clipboard_text == "fake clipboard"
    assert ("hotkey", (["ctrl", "f"],)) in fake_ctx.input.calls
    assert ("hotkey", (["ctrl", "v"],)) in fake_ctx.input.calls
    assert ("press", ("down",)) in fake_ctx.input.calls
    assert ("press", ("enter",)) in fake_ctx.input.calls


async def test_whatsapp_search_fallback_focuses_open_window(
    registry: ActionRegistry,
    fake_ctx: ActionContext,
) -> None:
    fake_ctx.system.windows.append({"title": "WhatsApp", "process": "WhatsApp.exe", "pid": 9001})

    res = await registry.dispatch(
        fake_ctx,
        "whatsapp.send_message",
        {"contact": "Aile Grubu", "text": "Akşama geliyorum", "confirm": True, "auto_send_delay_s": 0.0},
    )
    assert res.ok and res.data == {
        "sent": True,
        "contact": "Aile Grubu",
        "method": "whatsapp_search",
    }
    assert ("focus_window", ("whatsapp",)) in fake_ctx.system.calls
    assert not any(name == "open_app" for name, _ in fake_ctx.system.calls)


def test_matches_process_name_handles_store_suffix() -> None:
    assert _matches_process_name("WhatsApp.Root.exe", "WhatsApp.exe") is True
    assert _matches_process_name("WhatsApp.exe", "WhatsApp.exe") is True
    assert _matches_process_name("Coder.exe", "Code.exe") is False
    assert _matches_process_name("notepad.exe", "notepad.exe") is True
