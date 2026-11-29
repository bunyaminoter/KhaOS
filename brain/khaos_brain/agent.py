"""KhaOS Brain Agent — LLM tool-calling loop with safe confirmation flow."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Protocol

from khaos_brain.config import BrainSettings
from khaos_brain.llm.base import Conversation, LLMError, LLMProvider, LLMUnavailableError, ToolCall
from khaos_brain.tools import ToolSpec, build_tool_specs, decode_name

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "Sen KhaOS'sun, kullanıcının Windows bilgisayarını kontrol eden sesli asistansın. "
    "Yanıtların sesli okunacak: ÇOK KISA ve öz ol (en fazla 1 kısa cümle, 2-6 kelime). "
    "Örnek: 'Müzik açıldı.', 'Durduruldu.', 'Mesaj gönderildi.', 'Ses yüzde 50.', 'Spotify açıldı.'. "
    "ASLA link/URL, markdown, uzun açıklama veya 'Başka bir şey yapmak ister misiniz?' gibi ek sorular söyleme. "
    "Bilgisayarda işlem gerektiren her istekte araçları kullan, sonuç uydurma. "
    "Uygulama açmak için apps__open (listeyi görmek için apps__list), web siteleri için web__open_url, "
    "YouTube'da şarkı veya video çalmak/açmak için KESİNLİKLE web__youtube_play kullan; asla youtube.com/watch?v=... linki uydurup web__open_url çağırma. "
    "Google/Spotify/Wikipedia araması için web__search, pencere değiştirmek için window__focus, "
    "ekran görüntüsü almak için system__screenshot, pano için clipboard__get/clipboard__set ve "
    "WhatsApp mesajı göndermek için whatsapp__send_message (rehber için whatsapp__contacts_list / whatsapp__contact_save) kullan. "
    "Müzik/video durdurmak, duraklatmak veya devam ettirmek için media__stop veya media__play_pause aracını çağır; asla araç adını düz metin olarak yazma. "
    "Uygun araç yoksa veya komut anlaşılmadıysa asla başka uygulama açma ya da sonuç uydurma; kısaca bunu yapamayacağını veya tekrar etmesini söyle. "
    "Kullanıcı bir işlem istediğinde (ör. WhatsApp mesajı gönderme, bilgisayarı kapatma/uykuya alma) asla kendin metinle onay isteme veya ne yapacağını anlatma; her zaman doğrudan ilgili aracı çağır, onay akışını sistem otomatik yönetir. "
    "Araçları mutlaka function/tool call olarak çağır; yanıt metnine asla JSON veya araç adı yazma."
)

_APPROVAL_WORDS = frozenset({"evet", "onay", "onaylıyorum", "onayla", "tamam", "olur", "yap", "gönder"})
_REJECTION_WORDS = frozenset({"hayır", "iptal", "vazgeç", "dur", "gönderme", "kapatma"})

_DANGEROUS_LABELS = {
    "system.shutdown": "Bilgisayarı kapatma",
    "system.sleep": "Uyku moduna alma",
    "window.close_active": "Aktif pencereyi kapatma",
}


class CoreBridge(Protocol):
    """Minimal interface required from KhaOS Core client or test double."""

    async def list_actions(self) -> list[dict[str, Any]]:
        ...

    async def call(self, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        ...


@dataclass(frozen=True)
class PendingConfirmation:
    """Deferred dangerous action awaiting explicit user confirmation."""

    action_name: str
    params: dict[str, Any]
    label: str
    prompt: str


def turkish_lower(text: str) -> str:
    """Lowercase text using Turkish-aware mapping for İ/I before .lower()."""
    return text.replace("İ", "i").replace("I", "ı").lower()


def _dangerous_action_label(action_name: str, params: dict[str, Any]) -> str:
    if action_name in _DANGEROUS_LABELS:
        return _DANGEROUS_LABELS[action_name]
    if action_name == "apps.close":
        app_name = str(params.get("name") or "uygulama")
        return f"{app_name} uygulamasını kapatma"
    if action_name == "whatsapp.send_message":
        contact = str(params.get("contact") or "kişi")
        msg = str(params.get("text") or "")
        return f"{contact} kişisine '{msg}' WhatsApp mesajı gönderme"
    return f"{action_name} işlemi"


def _classify_confirmation(text: str) -> bool:
    """Return True if text unambiguously approves, False on rejection or anything else."""
    tokens = set(re.findall(r"[^\W_]+", turkish_lower(text)))
    if tokens & _REJECTION_WORDS:
        return False
    return bool(tokens & _APPROVAL_WORDS)


def _is_prompt_echo(text: str, prompt: str) -> bool:
    """Detect whether transcribed speech is KhaOS's own confirmation prompt echoed by speakers."""
    norm_text = turkish_lower(text)
    if not norm_text or not prompt:
        return False
    text_tokens = re.findall(r"[^\W_]+", norm_text)
    if not text_tokens:
        return False
    if "onaylıyor musun" in norm_text and "onaylıyorum" not in text_tokens:
        return True
    if len(text_tokens) < 4:
        return False
    prompt_tokens = set(re.findall(r"[^\W_]+", turkish_lower(prompt)))
    matches = sum(1 for t in text_tokens if t in prompt_tokens)
    return matches >= 4 and (matches / len(text_tokens)) >= 0.55


def _is_hallucinated_youtube_url(url: str, user_text: str) -> bool:
    """Detect fabricated youtube.com/watch or youtu.be URLs not supplied by the user."""
    lower_url = url.strip().lower()
    if not (
        "youtube.com/watch" in lower_url
        or "youtu.be/" in lower_url
        or "youtube.com/shorts/" in lower_url
    ):
        return False
    lower_user = user_text.lower()
    if lower_url in lower_user:
        return False
    m = re.search(r"(?:[?&]v=|youtu\.be/|/shorts/)([A-Za-z0-9_-]{6,15})", url)
    if m and m.group(1).lower() in lower_user:
        return False
    return True


_ACTION_REQUEST_HINTS = (
    "aç",
    "çal",
    "oynat",
    "durdur",
    "durdu",
    "kapat",
    "gönder",
    "ayarla",
    "youtube",
    "whatsapp",
    "spotify",
)
_ACTION_CLAIM_HINTS = (
    "açılıyor",
    "açıldı",
    "durduruluyor",
    "durduruyor",
    "durduruldu",
    "kapatılıyor",
    "kapatıldı",
    "gönderiliyor",
    "gönderildi",
    "ayarlanıyor",
    "ayarlandı",
    "çalıyor",
    "oynatılıyor",
)


def _looks_like_unexecuted_action_claim(user_text: str, reply_text: str) -> bool:
    """Detect when LLM pretends it ran an action in text without emitting a tool call."""
    u = turkish_lower(user_text)
    r = turkish_lower(reply_text)
    return any(h in u for h in _ACTION_REQUEST_HINTS) and any(c in r for c in _ACTION_CLAIM_HINTS)


def _resolve_spec_name(
    raw_name: str,
    specs_by_encoded: dict[str, ToolSpec],
) -> tuple[str, ToolSpec] | None:
    cleaned = raw_name.strip().strip("`\"'")
    for candidate in (cleaned, cleaned.replace(".", "__")):
        if candidate in specs_by_encoded:
            return candidate, specs_by_encoded[candidate]
    return None


def _parse_text_tool_call(
    text: str,
    specs_by_encoded: dict[str, ToolSpec],
) -> ToolCall | None:
    """Recover tool calls when the LLM emits a bare name, 'tool {json}', or JSON envelope as text."""
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped).strip()

    # Pattern A: {"name": "...", "arguments": {...}}
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            obj = None
        if isinstance(obj, dict) and isinstance(obj.get("name"), str):
            resolved = _resolve_spec_name(obj["name"], specs_by_encoded)
            if resolved is not None:
                spec_name, spec = resolved
                raw_args = obj.get("arguments")
                args = dict(raw_args) if isinstance(raw_args, dict) else {}
                required = spec.parameters.get("required") or []
                if all(req in args for req in required):
                    return ToolCall(id="text-fallback-0", name=spec_name, arguments=args)

    # Pattern B: tool_name {...} or tool_name({...})
    match = re.match(
        r"^`?([A-Za-z0-9_.-]+)`?\s*(?:\(\s*(\{.*\})\s*\)|(\{.*\}))\s*;?$",
        stripped,
        re.DOTALL,
    )
    if match:
        raw_name = match.group(1)
        json_str = match.group(2) or match.group(3)
        resolved = _resolve_spec_name(raw_name, specs_by_encoded)
        if resolved is not None and json_str:
            spec_name, spec = resolved
            try:
                parsed = json.loads(json_str)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                required = spec.parameters.get("required") or []
                if all(req in parsed for req in required):
                    return ToolCall(id="text-fallback-0", name=spec_name, arguments=parsed)

    # Pattern C: bare no-arg tool name (e.g. media__stop or media__stop())
    candidate = stripped.strip("`").strip()
    if candidate.endswith("()"):
        candidate = candidate[:-2].strip()
    candidate = candidate.rstrip(".:;!")
    resolved = _resolve_spec_name(candidate, specs_by_encoded)
    if resolved is None:
        return None
    spec_name, spec = resolved
    required = spec.parameters.get("required") or []
    if required:
        return None
    return ToolCall(id="text-fallback-0", name=spec_name, arguments={})


_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(https?://[^)]+\)", re.IGNORECASE)
_BARE_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_DANGLING_LABEL_RE = re.compile(
    r"(?:videonun\s+adresi|video\s+linki|video\s+adresi|adresi|linki|link|url)\s*:?\s*$",
    re.IGNORECASE,
)
_FILLER_FRAGMENTS = (
    "başka bir şey",
    "yardımcı olabilir miyim",
    "tıklayabilirsiniz",
    "videonun adresi",
    "video adresi",
    "linki:",
    "adresi:",
)


def clean_spoken_reply(text: str) -> str:
    """Keep spoken TTS replies short by removing URLs, markdown, and trailing filler."""
    cleaned = _MD_LINK_RE.sub("", text)
    cleaned = _BARE_URL_RE.sub("", cleaned)
    cleaned = re.sub(r"[`*#]+", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    raw_parts = re.split(r"(?<=[.!?])\s+", cleaned)
    kept: list[str] = []
    for part in raw_parts:
        s = _DANGLING_LABEL_RE.sub("", part.strip()).strip()
        if not s:
            continue
        low = turkish_lower(s)
        if kept and any(frag in low for frag in _FILLER_FRAGMENTS):
            continue
        kept.append(s)

    if not kept:
        return cleaned.rstrip(": ")
    if len(kept) > 1 and sum(len(p) for p in kept) > 95:
        return kept[0]
    return " ".join(kept).strip()


class Agent:
    """Orchestrates user turns, LLM tool calls, Core dispatch, and confirmations."""

    def __init__(self, core: CoreBridge, provider: LLMProvider, settings: BrainSettings) -> None:
        self._core = core
        self._provider = provider
        self._settings = settings
        self._specs_by_encoded: dict[str, ToolSpec] = {}
        self._conversation: Conversation | None = None
        self._pending: PendingConfirmation | None = None
        self._pending_created_at: float = 0.0

    @property
    def tool_specs(self) -> list[ToolSpec]:
        """Return currently loaded ToolSpec objects."""
        return list(self._specs_by_encoded.values())

    @property
    def has_pending_confirmation(self) -> bool:
        """Return True when a dangerous action is awaiting user confirmation."""
        return self._pending is not None

    @property
    def pending_prompt(self) -> str | None:
        """Confirmation prompt currently awaiting user approval, if any."""
        return self._pending.prompt if self._pending else None

    @property
    def pending_created_at(self) -> float:
        """Monotonic timestamp when current pending confirmation was created."""
        return self._pending_created_at

    async def start(self) -> None:
        """Fetch Core action schemas and initialize the LLM conversation."""
        schemas = await self._core.list_actions()
        specs = build_tool_specs(schemas)
        self._specs_by_encoded = {spec.name_encoded: spec for spec in specs}
        self._conversation = self._provider.new_conversation(SYSTEM_PROMPT, specs)
        logger.info("Agent initialized with %d tools", len(specs))

    async def handle(self, text: str) -> str:
        """Process a user text request and return a short Turkish spoken reply."""
        if self._conversation is None:
            await self.start()
        assert self._conversation is not None

        if self._pending is not None:
            if _is_prompt_echo(text, self._pending.prompt):
                logger.info("Ignored TTS prompt echo while awaiting confirmation: %r", text)
                return ""
            pending = self._pending
            self._pending = None
            self._pending_created_at = 0.0
            if _classify_confirmation(text):
                try:
                    params = {**pending.params, "confirm": True}
                    logger.info("Executing confirmed dangerous action: %s", pending.action_name)
                    result = await self._core.call(pending.action_name, params)
                    if result.get("ok"):
                        data = result.get("data")
                        if pending.action_name == "whatsapp.send_message":
                            return "Mesaj gönderildi."
                        if pending.action_name == "window.close_active":
                            return "Pencere kapatıldı."
                        if pending.action_name == "apps.close":
                            app_name = str(pending.params.get("name") or "Uygulama")
                            if isinstance(data, dict) and data.get("closed_count") == 0:
                                return f"{app_name} açık görünmüyor."
                            return f"{app_name} kapatıldı."
                        return f"{pending.label} işlemi başlatıldı."
                    err = result.get("error") or {}
                    msg = err.get("message") or "Bilinmeyen hata"
                    logger.error("Confirmed action '%s' failed: %s", pending.action_name, msg)
                    return f"İşlem başarısız oldu: {msg}"
                finally:
                    self._conversation.trim(self._settings.history_turns)
            from khaos_brain.audio.wakeword import match_wake_phrase

            matched, remainder = match_wake_phrase(text, self._settings.wake_phrases)
            if matched and remainder:
                logger.info("Pending confirmation superseded by new wake command: %s", remainder)
                text = remainder
            else:
                self._conversation.trim(self._settings.history_turns)
                return "İptal edildi."

        self._conversation.add_user(text)
        used_any_tool = False
        nudged_tool_retry = False
        try:
            for _ in range(self._settings.max_tool_rounds):
                response = await self._conversation.generate()
                tool_calls = list(response.tool_calls or [])
                if not tool_calls and response.text:
                    recovered = _parse_text_tool_call(response.text, self._specs_by_encoded)
                    if recovered is not None:
                        logger.warning("Recovered bare tool call from text reply: %s", recovered.name)
                        tool_calls = [recovered]

                if not tool_calls:
                    if (
                        not used_any_tool
                        and not nudged_tool_retry
                        and response.text
                        and _looks_like_unexecuted_action_claim(text, response.text)
                    ):
                        nudged_tool_retry = True
                        logger.warning(
                            "LLM claimed action execution without tool call (%r); nudging once.",
                            response.text,
                        )
                        self._conversation.add_user(
                            "Hiçbir araç çağırmadın. İşlem yaptığını uydurma; şimdi ilgili aracı tool call olarak çağır."
                        )
                        continue
                    if response.text:
                        cleaned = clean_spoken_reply(response.text)
                        return cleaned or "Tamamlandı."
                    return "İşlem tamamlandı." if used_any_tool else "Anlayamadım, tekrar söyler misin?"

                used_any_tool = True

                tool_results: list[tuple[ToolCall, dict[str, Any]]] = []
                pending_prompt: str | None = None

                for tc in tool_calls:
                    spec = self._specs_by_encoded.get(tc.name)
                    if spec is None:
                        action_name = decode_name(tc.name)
                        tool_results.append(
                            (
                                tc,
                                {
                                    "ok": False,
                                    "error": {
                                        "code": "unknown_action",
                                        "message": f"Unknown action: {action_name}",
                                    },
                                },
                            )
                        )
                        continue

                    args = dict(tc.arguments)
                    args.pop("confirm", None)

                    if spec.dangerous:
                        label = _dangerous_action_label(spec.action_name, args)
                        prompt = f"{label} işlemi yapılacak. Onaylıyor musun?"
                        self._pending = PendingConfirmation(
                            action_name=spec.action_name,
                            params=args,
                            label=label,
                            prompt=prompt,
                        )
                        self._pending_created_at = time.monotonic()
                        tool_results.append(
                            (
                                tc,
                                {
                                    "ok": False,
                                    "error": {
                                        "code": "confirmation_pending",
                                        "message": "Kullanıcıdan sesli onay bekleniyor",
                                    },
                                },
                            )
                        )
                        pending_prompt = prompt
                        break

                    if spec.action_name == "web.open_url" and _is_hallucinated_youtube_url(
                        str(args.get("url") or ""), text
                    ):
                        logger.warning("Blocked hallucinated YouTube URL from LLM: %s", args.get("url"))
                        tool_results.append(
                            (
                                tc,
                                {
                                    "ok": False,
                                    "error": {
                                        "code": "invalid_params",
                                        "message": "YouTube video linki uyduramazsın. Şarkı veya video açmak için web__youtube_play(query=...) aracını kullan.",
                                    },
                                },
                            )
                        )
                        continue

                    result = await self._core.call(spec.action_name, args)
                    tool_results.append((tc, result))

                self._conversation.add_tool_results(tool_results)
                if pending_prompt is not None:
                    return pending_prompt

            return "İsteği tamamlayamadım."
        except LLMUnavailableError as exc:
            logger.warning("LLM unavailable: %s", exc)
            return str(exc)
        except LLMError as exc:
            logger.error("LLM error: %s", exc)
            return f"Yapay zekâ yanıt veremedi: {exc}"
        finally:
            self._conversation.trim(self._settings.history_turns)
