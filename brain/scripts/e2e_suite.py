"""Comprehensive live E2E test harness for KhaOS Brain + Layered Groq/Gemini + Core tools."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from khaos_brain.agent import Agent
from khaos_brain.config import load_brain_settings, resolve_core_token
from khaos_brain.llm import create_provider


def _tiny_png_b64() -> str:
    def chunk(tag: bytes, data: bytes) -> bytes:
        import zlib

        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    import zlib

    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0)
    raw = b"\x00\xff\x00\x00\x00\xff\x00\x00\x00\x00\xff\xff\xff\xff"
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    return base64.b64encode(png).decode("ascii")


def _load_core_schemas(token: str | None) -> list[dict[str, Any]]:
    """Fetch full action schema list from running Core or directly from Core registry."""
    if token:
        try:
            r = httpx.get(
                "http://127.0.0.1:8765/actions",
                headers={"X-KhaOS-Token": token},
                timeout=3.0,
            )
            if r.status_code == 200:
                actions = r.json().get("actions") or []
                if actions:
                    return list(actions)
        except Exception:
            pass

    repo_root = Path(__file__).resolve().parents[2]
    core_py = repo_root / "core" / ".venv" / "Scripts" / "python.exe"
    code = (
        "import json, khaos_core.actions; "
        "from khaos_core.actions.registry import action_registry; "
        "print(json.dumps(action_registry.list_schemas()))"
    )
    out = subprocess.check_output([str(core_py), "-c", code], cwd=str(repo_root / "core"))
    return list(json.loads(out.decode("utf-8")))


class RecordingCoreBridge:
    """Safe sandbox CoreBridge recording exact actions/params without mutating host windows."""

    def __init__(self, schemas: list[dict[str, Any]]) -> None:
        self._schemas = schemas
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._contacts = [
            {"name": "abim", "phone": "+15550000001"},
            {"name": "annem", "phone": "+15550000002"},
            {"name": "ezgi", "phone": "+15550000003"},
        ]
        self._apps = [
            "whatsapp",
            "spotify",
            "discord",
            "vscode",
            "chrome",
            "instagram",
            "twitter",
            "steam",
            "notepad",
            "calculator",
            "youtube",
            "fizy",
            "terminal",
            "edge",
            "opera",
        ]

    async def list_actions(self) -> list[dict[str, Any]]:
        return self._schemas

    async def call(self, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        clean = dict(params or {})
        self.calls.append((name, clean))

        if name == "whatsapp.contacts_list":
            return {"ok": True, "data": {"contacts": list(self._contacts), "count": len(self._contacts)}}
        if name == "apps.list":
            return {
                "ok": True,
                "data": {"apps": [{"name": a, "launch": a, "process": f"{a}.exe"} for a in self._apps]},
            }
        if name == "apps.open":
            return {"ok": True, "data": {"app": clean.get("name"), "launched": True}}
        if name == "apps.close":
            return {"ok": True, "data": {"app": clean.get("name"), "closed": 1}}
        if name == "volume.get":
            return {"ok": True, "data": {"level": 50, "muted": False}}
        if name == "volume.set":
            return {"ok": True, "data": {"level": clean.get("level", 50)}}
        if name == "media.stop":
            return {"ok": True, "data": {"status": "stopped"}}
        if name == "window.list":
            return {
                "ok": True,
                "data": {"windows": [{"title": "Google Chrome"}, {"title": "Visual Studio Code"}]},
            }
        if name == "system.screenshot":
            return {"ok": True, "data": {"captured": True}}
        if name == "system.capture_screen":
            return {"ok": True, "data": {"image_b64": _tiny_png_b64(), "mime_type": "image/png", "width": 2, "height": 2}}
        if name == "web.search":
            return {"ok": True, "data": {"query": clean.get("query"), "engine": clean.get("engine", "google")}}
        if name == "web.youtube_play":
            return {"ok": True, "data": {"query": clean.get("query"), "method": "direct_video", "opened": True}}
        if name == "web.open_url":
            return {"ok": True, "data": {"url": clean.get("url"), "opened": True}}
        if name == "whatsapp.send_message":
            return {"ok": True, "data": {"contact": clean.get("contact"), "sent": True, "verified": True}}
        return {"ok": True, "data": clean}


@dataclass(frozen=True)
class E2ECase:
    category: str
    prompt: str
    expect_action: str | None = None
    expect_arg_contains: tuple[str, str] | None = None
    expect_reply_contains: str | None = None
    confirm_reply: str | None = None
    fresh_agent: bool = False


async def _run_suite() -> int:
    settings = load_brain_settings()
    try:
        token = resolve_core_token(settings)
    except Exception:
        token = None
    schemas = _load_core_schemas(token)

    print(
        f"E2E Config: provider={settings.provider} model={settings.groq_model if settings.provider == 'groq' else settings.gemini_model} "
        f"hybrid={settings.gemini_hybrid_routing} schemas={len(schemas)}",
        flush=True,
    )

    tmp_cfg = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    os.environ["KHAOS_CONFIG_DIR"] = tmp_cfg.name

    try:
        provider = create_provider(settings)
        core = RecordingCoreBridge(schemas)
        agent = Agent(core, provider, settings)
        await agent.start()

        cases = [
            # 1) Basit sohbet
            E2ECase("Sohbet", "Ne yapıyorsun canım?", expect_action=None),
            # 2) Uygulamalar (apps.open / apps.close)
            E2ECase("Uygulama", "WhatsApp'ı aç", expect_action="apps.open", expect_arg_contains=("name", "whatsapp")),
            E2ECase("Uygulama", "Spotify'ı aç", expect_action="apps.open", expect_arg_contains=("name", "spotify")),
            E2ECase("Uygulama", "Discord'u aç", expect_action="apps.open", expect_arg_contains=("name", "discord")),
            E2ECase("Uygulama", "VS Code'u aç", expect_action="apps.open", expect_arg_contains=("name", "vscode")),
            E2ECase("Uygulama", "Instagram'ı aç", expect_action="apps.open", expect_arg_contains=("name", "instagram")),
            E2ECase("Uygulama", "Steam'i aç", expect_action="apps.open", expect_arg_contains=("name", "steam")),
            E2ECase("Uygulama", "Hesap makinesini aç", expect_action="apps.open", expect_arg_contains=("name", "calc")),
            E2ECase("Uygulama", "Chrome'u aç", expect_action="apps.open", expect_arg_contains=("name", "chrome")),
            E2ECase("Uygulama", "WhatsApp'ı kapat", expect_action="apps.close", expect_arg_contains=("name", "whatsapp")),
            # 3) Google & YouTube
            E2ECase("Google", "Google'da diyot lazer araştır", expect_action="web.search", expect_arg_contains=("query", "diyot lazer")),
            E2ECase("Google", "twitter.com sitesini aç", expect_action="web.open_url"),
            E2ECase("YouTube", "YouTube'u aç", expect_action="apps.open", expect_arg_contains=("name", "youtube")),
            E2ECase("YouTube", "YouTube'da Beni Aşka İnandır şarkısını aç", expect_action="web.youtube_play", expect_arg_contains=("query", "beni aşka")),
            # 4) WhatsApp (liste + gönder+onay + bulanık eşleşme + olmayan kişi)
            E2ECase("WhatsApp", "WhatsApp rehberindeki kişileri listele", expect_action="whatsapp.contacts_list"),
            E2ECase("WhatsApp", "WhatsApp'ta abime nasılsın mesajı gönder", expect_action="whatsapp.send_message", expect_arg_contains=("contact", "abim"), confirm_reply="Evet"),
            E2ECase("WhatsApp", "WhatsApp'ta izgiye selam yaz", expect_reply_contains="ezgi", confirm_reply="Hayır"),
            E2ECase("WhatsApp", "WhatsApp'ta olmayanbiri adlı kişiye selam yaz", expect_reply_contains="bulunamadı"),
            # 5) Sistem & Medya & Ses
            E2ECase("Sistem", "Ses seviyesi kaç?", expect_action="volume.get"),
            E2ECase("Sistem", "Sesi yüzde 45 yap", expect_action="volume.set"),
            E2ECase("Medya", "Müziği durdur", expect_action="media.stop"),
            E2ECase("Sistem", "Açık pencereleri listele", expect_action="window.list"),
            # 6) Yerel Hafıza & Ekran Görme & Katman 2 Analiz
            E2ECase("Hafıza", "Yarın saat 10da diş randevum var bunu not al", expect_reply_contains=""),
            E2ECase("Hafıza", "Diş randevum ne zamandı?", expect_reply_contains="10", fresh_agent=True),
            E2ECase("Görme", "Ekranda ne hata var analiz et", expect_action="system.capture_screen", fresh_agent=True),
            E2ECase("Katman-2", "Python'da async await neden kullanılır kısaca analiz et", expect_action=None, fresh_agent=True),
        ]

        passed = 0
        failed = 0
        results: list[dict[str, Any]] = []

        for idx, case in enumerate(cases, start=1):
            if case.fresh_agent:
                # Reset agent completely so recall/vision tests don't rely on chat context
                provider = create_provider(settings)
                agent = Agent(core, provider, settings)
                await agent.start()
            elif agent._conversation is not None:
                agent._conversation.trim(0)

            start_calls = len(core.calls)
            t0 = time.perf_counter()
            reply = await agent.handle(case.prompt)
            elapsed = time.perf_counter() - t0
            if elapsed >= 0.05:
                await asyncio.sleep(2.8)

            confirm_elapsed = 0.0
            confirm_out = ""
            if case.confirm_reply is not None and agent.has_pending_confirmation:
                tc0 = time.perf_counter()
                confirm_out = await agent.handle(case.confirm_reply)
                confirm_elapsed = time.perf_counter() - tc0

            new_calls = core.calls[start_calls:]
            called_names = [n for n, _ in new_calls]

            ok = True
            reason = ""
            if case.expect_action is not None:
                if case.expect_action not in called_names:
                    ok = False
                    reason = f"expected action {case.expect_action}, got {called_names}"
                elif case.expect_arg_contains is not None:
                    k, sub = case.expect_arg_contains
                    matching = [p for n, p in new_calls if n == case.expect_action]
                    val = " ".join(str(m.get(k, "")).lower() for m in matching)
                    if sub.lower() not in val:
                        ok = False
                        reason = f"expected {k}~={sub!r}, got {matching}"
            if ok and case.expect_reply_contains is not None:
                combined = f"{reply} {confirm_out}".replace("İ", "i").lower()
                if case.expect_reply_contains.lower() not in combined:
                    ok = False
                    reason = f"expected reply containing {case.expect_reply_contains!r}, got {reply!r}"

            if ok:
                passed += 1
                tag = "PASS"
            else:
                failed += 1
                tag = "FAIL"

            print(
                f"[{idx:02d}/{len(cases)}] {tag} | {case.category:8s} | {elapsed:.2f}s | "
                f"calls={called_names} | {case.prompt!r} -> {reply!r}"
                + (f" [confirm={confirm_out!r}]" if confirm_out else "")
                + (f" [REASON: {reason}]" if reason else ""),
                flush=True,
            )
            results.append({"ok": ok, "category": case.category, "elapsed": elapsed})

        print(f"\nSUMMARY: {passed}/{len(cases)} PASSED, {failed} FAILED", flush=True)
        return 0 if failed == 0 else 1
    finally:
        tmp_cfg.cleanup()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_run_suite()))
