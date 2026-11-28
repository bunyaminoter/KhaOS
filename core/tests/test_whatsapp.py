"""Tests for WhatsApp contact management and confirmed message sending."""

from __future__ import annotations

import pytest

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionRegistry
from khaos_core.actions.whatsapp import normalize_phone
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
        {"contact": "Tanımsız Kişi", "text": "selam", "confirm": True, "auto_send_delay_s": 0.0},
    )
    assert not res.ok
    assert res.error and res.error.code == "invalid_params"
