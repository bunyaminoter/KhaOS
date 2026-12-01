"""WhatsApp contact management and confirmed message sending actions."""

from __future__ import annotations

import logging
import re
from typing import Any

from pydantic import Field

from khaos_core.actions.context import ActionContext
from khaos_core.actions.registry import ActionParams, ActionUnverified, EmptyParams, action
from khaos_core.config import save_settings

logger = logging.getLogger(__name__)


def _tr_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower().strip()


_TR_FOLD_MAP = str.maketrans("çğıöşü", "cgiosu")


def _fold_tr(text: str) -> str:
    return _tr_lower(text).translate(_TR_FOLD_MAP)


def resolve_contact(query: str, contacts: dict[str, str]) -> tuple[str, str] | None:
    """Resolve a saved contact by exact, diacritic-folded, prefix, or substring match."""
    q_lower = _tr_lower(query)
    q_folded = _fold_tr(query)
    if not q_lower:
        return None

    items = list(contacts.items())
    for name, phone in items:
        if _tr_lower(name) == q_lower:
            return name, phone

    folded_exact = [(name, phone) for name, phone in items if _fold_tr(name) == q_folded]
    if len(folded_exact) == 1:
        return folded_exact[0]
    if len(folded_exact) > 1:
        names = ", ".join(n for n, _ in folded_exact[:5])
        raise ValueError(
            f"Rehberde '{query}' ile eşleşen birden fazla kişi var: {names}. Hangisini kastettin?"
        )

    prefix_matches = [
        (name, phone)
        for name, phone in items
        if _fold_tr(name).startswith(q_folded)
        or any(tok.startswith(q_folded) for tok in _fold_tr(name).split())
    ]
    if len(prefix_matches) == 1:
        return prefix_matches[0]
    if len(prefix_matches) > 1:
        names = ", ".join(n for n, _ in prefix_matches[:5])
        raise ValueError(
            f"Rehberde '{query}' ile eşleşen birden fazla kişi var: {names}. Hangisini kastettin?"
        )

    substring_matches = [(name, phone) for name, phone in items if q_folded in _fold_tr(name)]
    if len(substring_matches) == 1:
        return substring_matches[0]
    if len(substring_matches) > 1:
        names = ", ".join(n for n, _ in substring_matches[:5])
        raise ValueError(
            f"Rehberde '{query}' ile eşleşen birden fazla kişi var: {names}. Hangisini kastettin?"
        )

    return None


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


class ContactSyncParams(ActionParams):
    """Parameters for whatsapp.contacts_sync."""

    contacts: dict[str, str] = Field(description="Mapping of contact display names to phone numbers.")
    replace: bool = Field(default=False, description="If true, replace existing saved contacts before importing.")


class SendWhatsAppParams(ActionParams):
    """Parameters for whatsapp.send_message."""

    contact: str = Field(
        min_length=1,
        max_length=100,
        description="Contact name (checked in local contacts first, then searched in WhatsApp Desktop) or phone number.",
    )
    text: str = Field(min_length=1, max_length=2000, description="Message text to send.")
    confirm: bool = Field(default=False, description="Must be true to send the WhatsApp message.")
    auto_send_delay_s: float = Field(
        default=2.5,
        ge=0.0,
        le=15.0,
        description="Extra startup time for locating the WhatsApp Desktop window.",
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


@action("whatsapp.contacts_sync", "Bulk sync phone contacts into KhaOS config.", ContactSyncParams)
def whatsapp_contacts_sync(ctx: ActionContext, params: ContactSyncParams) -> dict[str, Any]:
    if len(params.contacts) > 5000:
        raise ValueError("En fazla 5000 kişi tek seferde senkronize edilebilir")

    if params.replace:
        ctx.settings.contacts.clear()

    imported = 0
    skipped = 0
    for raw_name, raw_phone in params.contacts.items():
        key = _tr_lower(raw_name)
        if not key:
            skipped += 1
            continue
        try:
            normalized = normalize_phone(raw_phone)
        except ValueError:
            skipped += 1
            continue
        ctx.settings.contacts[key] = normalized
        imported += 1

    save_settings(ctx.settings)
    return {
        "imported": imported,
        "skipped": skipped,
        "total": len(ctx.settings.contacts),
    }


@action(
    "whatsapp.send_message",
    "Send a WhatsApp message to a saved contact or phone number; verify it in WhatsApp Desktop.",
    SendWhatsAppParams,
    dangerous=True,
)
def whatsapp_send_message(ctx: ActionContext, params: SendWhatsAppParams) -> dict[str, Any]:
    match = resolve_contact(params.contact, ctx.settings.contacts)
    if match is not None:
        matched_name, saved_phone = match
        phone_digits = normalize_phone(saved_phone)
        res = ctx.system.send_whatsapp_message(phone_digits, params.text, ctx.input, delay_s=params.auto_send_delay_s)
        if not res.get("verified"):
            logger.warning("WhatsApp message submission could not be verified (saved contact)")
            if res.get("status") == "not_focused":
                raise ActionUnverified("WhatsApp mesaj kutusu odaklanamadı; mesaj gönderilmedi.")
            raise ActionUnverified("Mesajın gönderildiği doğrulanamadı. WhatsApp sohbetini kontrol et.")
        logger.info("WhatsApp message verified in desktop UI (saved contact)")
        return {"contact": params.contact, "matched_contact": matched_name, **res}

    if any(ch.isdigit() for ch in params.contact):
        phone_digits = normalize_phone(params.contact)
        res = ctx.system.send_whatsapp_message(phone_digits, params.text, ctx.input, delay_s=params.auto_send_delay_s)
        if not res.get("verified"):
            logger.warning("WhatsApp message submission could not be verified (phone number)")
            if res.get("status") == "not_focused":
                raise ActionUnverified("WhatsApp mesaj kutusu odaklanamadı; mesaj gönderilmedi.")
            raise ActionUnverified("Mesajın gönderildiği doğrulanamadı. WhatsApp sohbetini kontrol et.")
        logger.info("WhatsApp message verified in desktop UI (phone number)")
        return {"contact": params.contact, **res}

    raise ValueError(
        f"Rehberde '{params.contact}' bulunamadı. Önce whatsapp.contact_save ile numara kaydedin."
    )
