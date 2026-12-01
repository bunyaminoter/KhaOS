"""Verified WhatsApp Desktop submission without modifying an existing draft.

WhatsApp's URI appends ``text=`` to a draft already in the composer. Open the
chat by phone only, inspect its composer, and enter text only when it is empty.
"""

from __future__ import annotations

import re
import time
import uuid
from typing import Any, Callable

from khaos_core.actions.registry import ActionUnverified


def _norm_draft(value: str) -> str:
    return value.rstrip("\r\n")


def _looks_like_chat_history_dump(value: str) -> bool:
    """Detect when Ctrl+A accidentally selected full WhatsApp chat history instead of the composer."""
    lines = [ln.strip() for ln in value.splitlines() if ln.strip()]
    if len(lines) >= 4 and len(re.findall(r"\b\d{1,2}:\d{2}\b", value)) >= 2:
        return True
    return False


def _draft_action(existing: str, requested: str) -> str:
    norm_existing = _norm_draft(existing)
    norm_requested = _norm_draft(requested)
    if norm_existing == norm_requested and norm_requested:
        return "use_existing"
    if not norm_existing:
        return "fill"
    raise ActionUnverified("Bu sohbette farklı bir taslak var; mevcut yazı korunarak gönderim durduruldu.")


def _read_draft(system: Any, keyboard: Any) -> str:
    """Copy only the focused composer selection and restore the user's clipboard."""
    if hasattr(system, "clipboard_has_image_or_files") and system.clipboard_has_image_or_files():
        raise RuntimeError("Panoda metin dışı veri var; taslağı okumak panoyu değiştireceği için gönderim durduruldu.")
    previous = system.get_clipboard()
    marker = f"khaos-empty-{uuid.uuid4().hex}"
    try:
        system.set_clipboard(marker)
        keyboard.hotkey(["ctrl", "a"])
        time.sleep(0.04)
        keyboard.hotkey(["ctrl", "c"])
        time.sleep(0.14)
        copied = system.get_clipboard()
        return "" if copied == marker else copied
    finally:
        system.set_clipboard(previous)


def _paste(system: Any, keyboard: Any, text: str, *, settle_s: float = 0.22) -> None:
    """Paste text into focused composer and wait for target app to read clipboard before restoring."""
    previous = system.get_clipboard()
    try:
        system.set_clipboard(text)
        keyboard.hotkey(["ctrl", "v"])
        if settle_s > 0:
            time.sleep(settle_s)
    finally:
        system.set_clipboard(previous)


def _locate_composer(automation: Any, uia: Any, root: Any, rect: Any) -> tuple[int, int, Any]:
    """Locate the WhatsApp message input control via UIA, falling back to scaled window coords."""
    width = rect.right - rect.left
    height = rect.bottom - rect.top
    fallback_x = rect.left + int(width * 0.64)
    fallback_y = rect.bottom - max(42, int(height * 0.06))

    for ctrl_type in (uia.UIA_EditControlTypeId, getattr(uia, "UIA_DocumentControlTypeId", 50030)):
        try:
            edits = root.FindAll(
                uia.TreeScope_Descendants,
                automation.CreatePropertyCondition(uia.UIA_ControlTypePropertyId, ctrl_type),
            )
        except Exception:
            continue
        if edits is None:
            continue
        best_elem = None
        best_top = -1
        for idx in range(edits.Length):
            try:
                elem = edits.GetElement(idx)
                if elem.CurrentIsOffscreen or not elem.CurrentIsEnabled:
                    continue
                b = elem.CurrentBoundingRectangle
                ew = b.right - b.left
                eh = b.bottom - b.top
                if ew < 80 or eh < 16:
                    continue
                if b.top < rect.top + int(height * 0.45):
                    continue
                if b.left < rect.left + int(width * 0.25):
                    continue
                if b.top > best_top:
                    best_top = b.top
                    best_elem = (elem, b)
            except Exception:
                continue
        if best_elem is not None:
            elem, b = best_elem
            cx = int((b.left + b.right) / 2)
            cy = int((b.top + b.bottom) / 2)
            return cx, cy, elem

    return fallback_x, fallback_y, None


def submit_message(
    hwnd: int, text: str, keyboard: Any, system: Any, *,
    can_type: Callable[[], bool],
) -> dict[str, Any]:
    """Submit once, then verify the exact draft left the composer."""
    import comtypes

    comtypes.CoInitialize()
    try:
        return _submit_message(hwnd, text, keyboard, system, can_type=can_type)
    finally:
        comtypes.CoUninitialize()


def _submit_message(
    hwnd: int, text: str, keyboard: Any, system: Any, *,
    can_type: Callable[[], bool],
) -> dict[str, Any]:
    import comtypes.client

    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient as uia

    automation = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
    root = automation.ElementFromHandle(hwnd)
    if root is None:
        raise RuntimeError("WhatsApp penceresi okunamadı; mesaj gönderilmedi.")

    rect = root.CurrentBoundingRectangle
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width < 640 or height < 400:
        raise RuntimeError("WhatsApp penceresi çok küçük; mesaj kutusu güvenle belirlenemedi.")

    composer_x, composer_y, composer_elem = _locate_composer(automation, uia, root, rect)
    wait_edit_deadline = time.monotonic() + 1.8
    while composer_elem is None and time.monotonic() < wait_edit_deadline:
        time.sleep(0.35)
        composer_x, composer_y, composer_elem = _locate_composer(automation, uia, root, rect)
    send_x = rect.right - max(42, int(width * 0.035))
    send_y = composer_y

    def _focus_composer() -> None:
        if composer_elem is not None:
            try:
                composer_elem.SetFocus()
            except Exception:
                pass
        keyboard.move_to(composer_x, composer_y)
        keyboard.click()
        time.sleep(0.14)

    _focus_composer()
    if not can_type():
        return {"sent": False, "verified": False, "status": "not_focused"}
    existing = _read_draft(system, keyboard)
    if _looks_like_chat_history_dump(existing):
        keyboard.press("esc")
        time.sleep(0.15)
        composer_x, composer_y, composer_elem = _locate_composer(automation, uia, root, rect)
        _focus_composer()
        existing = _read_draft(system, keyboard)
        if _looks_like_chat_history_dump(existing):
            return {"sent": False, "verified": False, "status": "not_focused"}

    action = _draft_action(existing, text)
    if action == "fill":
        observed = ""
        for attempt in range(4):
            if attempt > 0:
                time.sleep(0.55)
                composer_x, composer_y, composer_elem = _locate_composer(automation, uia, root, rect)
                _focus_composer()
                if not can_type():
                    return {"sent": False, "verified": False, "status": "not_focused"}
            _paste(system, keyboard, text)
            time.sleep(0.14)
            observed = _read_draft(system, keyboard)
            if _norm_draft(observed) == _norm_draft(text):
                break
            if observed:
                break
        if _norm_draft(observed) != _norm_draft(text):
            if _norm_draft(observed).endswith(_norm_draft(text)):
                keyboard.hotkey(["ctrl", "z"])
            raise RuntimeError("Mesaj kutusundaki metin doğrulanamadı; gönderim yapılmadı.")

    if not can_type():
        return {"sent": False, "verified": False, "status": "not_focused"}

    # Fast path: pressing Enter inside the verified composer avoids a slow full-DOM Button scan
    keyboard.press("enter")

    button_fallback_tried = False
    start_wait = time.monotonic()
    deadline = start_wait + 5.0
    while time.monotonic() < deadline:
        time.sleep(0.22)
        _focus_composer()
        if can_type():
            remaining = _read_draft(system, keyboard)
            if not _norm_draft(remaining):
                return {"sent": True, "verified": True, "verification": "draft_cleared_after_send"}
            if (
                not button_fallback_tried
                and (time.monotonic() - start_wait) >= 0.9
                and _norm_draft(remaining) == _norm_draft(text)
            ):
                button_fallback_tried = True
                buttons = root.FindAll(
                    uia.TreeScope_Descendants,
                    automation.CreatePropertyCondition(uia.UIA_ControlTypePropertyId, uia.UIA_ButtonControlTypeId),
                )
                max_dx = max(55, int(width * 0.06))
                max_dy = max(45, int(height * 0.06))
                send_button = None
                if buttons is not None:
                    for index in range(buttons.Length):
                        try:
                            candidate = buttons.GetElement(index)
                            bounds = candidate.CurrentBoundingRectangle
                            cx = (bounds.left + bounds.right) / 2
                            cy = (bounds.top + bounds.bottom) / 2
                            if (
                                not candidate.CurrentIsOffscreen
                                and candidate.CurrentIsEnabled
                                and cx > composer_x
                                and abs(cx - send_x) <= max_dx
                                and abs(cy - send_y) <= max_dy
                            ):
                                send_button = candidate
                                break
                        except Exception:
                            continue
                if send_button is not None:
                    invoked_uia = False
                    try:
                        pattern = send_button.GetCurrentPattern(uia.UIA_InvokePatternId)
                        if pattern is not None:
                            pattern.QueryInterface(uia.IUIAutomationInvokePattern).Invoke()
                            invoked_uia = True
                    except Exception:
                        invoked_uia = False
                    if not invoked_uia:
                        b = send_button.CurrentBoundingRectangle
                        keyboard.move_to(int((b.left + b.right) / 2), int((b.top + b.bottom) / 2))
                        keyboard.click()
                else:
                    keyboard.move_to(send_x, send_y)
                    keyboard.click()
    return {"sent": False, "verified": False, "status": "unverified"}
