"""WhatsApp contact management and confirmed message sending actions."""

from __future__ import annotations

import re
import time
from typing import Any

from pydantic import Field

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionParams, EmptyParams, action
from khaos_core.config import save_settings


def _tr_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower().strip()


def normalize_phone(raw: str) -> str:
    """Normalize a phone string to digits with Turkish 90 prefix when applicable."""
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits.startswith("05"):
        digits = "90" + digits[1:]
    elif len(digits) == 10 and digits.startswith("5"):
        digits = "90" + digits
    if not (7 <= len(digits) <= 15):
        raise ValueError(f"Invalid phone number: {raw!r}")
    return digits


class ContactSaveParams(ActionParams):
    """Parameters for whatsapp.contact_save."""

    name: str = Field(min_length=1, max_length=100, description="Contact alias name (e.g. 'abim').")
    phone: str = Field(min_length=7, max_length=30, description="Phone number (e.g. '+905551234567' or '0555...').")


class SendWhatsAppParams(ActionParams):
    """Parameters for whatsapp.send_message."""

    contact: str = Field(min_length=1, max_length=100, description="Saved contact name or phone number.")
    text: str = Field(min_length=1, max_length=2000, description="Message text to send.")
    confirm: bool = Field(default=False, description="Must be true to send the WhatsApp message.")
    auto_send_delay_s: float = Field(
        default=2.0,
        ge=0.0,
        le=10.0,
        description="Seconds to wait for WhatsApp Desktop before pressing Enter.",
    )


@action("whatsapp.contacts_list", "List saved WhatsApp contacts.", EmptyParams)
def whatsapp_contacts_list(ctx: ActionContext, params: EmptyParams) -> dict[str, Any]:
    contacts = [
        {"name": name, "phone": phone}
        for name, phone in sorted(ctx.settings.contacts.items())
    ]
    return {"contacts": contacts}


@action("whatsapp.contact_save", "Save or update a WhatsApp contact in config.", ContactSaveParams)
def whatsapp_contact_save(ctx: ActionContext, params: ContactSaveParams) -> dict[str, Any]:
    key = _tr_lower(params.name)
    if not key:
        raise ValueError("Contact name cannot be empty")
    normalized = normalize_phone(params.phone)
    ctx.settings.contacts[key] = normalized
    save_settings(ctx.settings)
    return {"name": key, "phone": normalized, "saved": True}


@action(
    "whatsapp.send_message",
    "Send a WhatsApp message to a saved contact or phone number.",
    SendWhatsAppParams,
    dangerous=True,
)
def whatsapp_send_message(ctx: ActionContext, params: SendWhatsAppParams) -> dict[str, Any]:
    key = _tr_lower(params.contact)
    phone_raw = None
    for saved_name, saved_phone in ctx.settings.contacts.items():
        if _tr_lower(saved_name) == key:
            phone_raw = saved_phone
            break

    if phone_raw is not None:
        phone_digits = normalize_phone(phone_raw)
    elif any(ch.isdigit() for ch in params.contact):
        phone_digits = normalize_phone(params.contact)
    else:
        raise ValueError(
            f"Rehberde '{params.contact}' bulunamadı. Önce whatsapp.contact_save ile numara kaydedin."
        )

    res = ctx.system.open_whatsapp_chat(phone_digits, params.text)
    if params.auto_send_delay_s > 0:
        time.sleep(params.auto_send_delay_s)
    ctx.input.press("enter")
    return {"sent": True, "contact": params.contact, **res}
