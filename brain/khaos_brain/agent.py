"""KhaOS Brain Agent — LLM tool-calling loop with safe confirmation flow."""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Protocol

from khaos_brain.config import BrainSettings, get_brain_config_path, get_config_dir
from khaos_brain.integrations.google_workspace import GoogleWorkspaceClient
from khaos_brain.integrations.weather import WeatherClient
from khaos_brain.llm.base import Conversation, LLMError, LLMProvider, LLMUnavailableError, ToolCall
from khaos_brain.memory import MemoryStore
from khaos_brain.tools import ToolSpec, build_tool_specs, decode_name, encode_name

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "Sen KhaOS'sun, kullanıcının Windows bilgisayarını kontrol eden sesli asistansın. Daima yalnızca Türkçe cevap ver. "
    "Yanıtların sesli okunacak: normal komutlarda ÇOK KISA ve öz ol (en fazla 1 kısa cümle, 2-6 kelime). "
    "Bilgi/özet/ekran/hafıza sorularında da gereksiz uzatma, en fazla 2-3 kısa ve net cümleyle özetle. "
    "Örnek: 'Müzik açıldı.', 'Durduruldu.', 'Mesaj gönderildi.', 'Ses yüzde 50.', 'Spotify açıldı.'. "
    "ASLA link/URL, markdown, uzun açıklama veya 'Başka bir şey yapmak ister misiniz?' gibi ek sorular söyleme. "
    "Bilgisayarda işlem gerektiren her istekte araçları kullan, sonuç uydurma. "
    "Uygulama açmak için apps__open (listeyi görmek için apps__list), web siteleri için web__open_url, "
    "YouTube'da şarkı veya video çalmak/açmak için KESİNLİKLE web__youtube_play kullan; asla youtube.com/watch?v=... linki uydurup web__open_url çağırma. "
    "Google/Spotify/Wikipedia araması için web__search, pencere değiştirmek için window__focus, "
    "ekran görüntüsü almak için system__screenshot, pano için clipboard__get/clipboard__set ve "
    "WhatsApp mesajı göndermek için whatsapp__send_message (rehber için whatsapp__contacts_list / whatsapp__contact_save) kullan. "
    "WhatsApp mesaj metnini (text) kullanıcının söylediği kelimelerle BİREBİR aynı yaz; asla 'selam' yerine 'Merhaba!' veya farklı kelimeler uydurma. "
    "Kullanıcı mesaj içeriğini söylemediyse whatsapp__send_message çağırma, kısaca 'Ne yazmamı istersin?' diye sor. "
    "Ekranda ne olduğunu görmek, hata okumak veya görseli yorumlamak için vision__analyze_screen(question=...) kullan. "
    "Kalıcı not/görev/bilgi kaydetmek için memory__save; geçmiş konuşmaları, 'dün ne yapmıştık?' gibi önceki işlemleri veya notları hatırlamak için memory__search / memory__recent kullan (gerekirse hatırladığın bilgiye göre uygulama/araç da çalıştır). "
    "Mail özeti için google__mail_summary, takvim için google__calendar_today, günlük özet/sabah brifingi için google__daily_briefing kullan. "
    "Hava durumu soruları için ('bugün hava nasıl', 'yarın hava nasıl olacak', 'kaç derece', 'yağmur var mı') kesinlikle weather__get aracını kullan ve kısa net Türkçe yanıtla. "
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


_APP_SYNONYM_MAP: dict[str, str] = {
    "googlechrome": "chrome",
    "google": "chrome",
    "operagx": "opera",
    "microsoftedge": "edge",
    "vscode": "vscode",
    "visualstudiocode": "vscode",
    "code": "vscode",
    "epicgames": "epic",
    "epicgameslauncher": "epic",
    "riotgames": "riot",
    "riotclient": "riot",
    "windowsterminal": "terminal",
    "komutistemi": "terminal",
    "cmd": "terminal",
    "powershell": "terminal",
    "notdefteri": "notepad",
    "hesapmakinesi": "calculator",
    "dosyagezgini": "explorer",
    "bubilgisayar": "explorer",
}


def _normalize_app_name(raw_name: str) -> str:
    cleaned = " ".join(turkish_lower(raw_name).split()).removesuffix(".exe").strip()
    compact = re.sub(r"[\s_-]+", "", cleaned)
    return _APP_SYNONYM_MAP.get(compact, cleaned)


def _youtube_home_request(text: str) -> bool:
    """A bare YouTube command requests the site, not a guessed video."""
    lowered = turkish_lower(text)
    remainder = re.sub(r"\bhey\s+khaos\b", "", lowered)
    remainder = re.sub(r"youtube(?:['’]?(?:u|yu|da|de|dan|den))?", "", remainder)
    remainder = re.sub(r"\b(?:aç|açar|açsana|mısın|misin|lütfen|bi|bir|siteyi|uygulamasını)\b", "", remainder)
    return "youtube" in lowered and not re.findall(r"[^\W_]+", remainder)


def _google_close_request(text: str) -> bool:
    """Detect commands asking to close Google / Chrome browser (e.g. 'Google'ı kapat')."""
    lowered = turkish_lower(text)
    if "kapat" not in lowered:
        return False
    if "youtube" in lowered or "whatsapp" in lowered or "spotify" in lowered or "discord" in lowered:
        return False
    if "google" not in lowered and "tarayıcı" not in lowered and "chrome" not in lowered:
        return False
    remainder = re.sub(r"\b(?:hey|ey|hei|hi|hay)?\s*(?:khaos|khoas|kaos|keos)\b", "", lowered)
    remainder = re.sub(
        r"\b(?:google|gugıl|chrome|tarayıcı)(?:['’]?(?:ı|i|u|ü|yı|yi|yu|yü))?\b",
        "",
        remainder,
    )
    remainder = re.sub(
        r"\b(?:kapat|kapatır|kapatabilir|kapatabilirsin|kapatsana|mısın|misin|lütfen|bi|bir|uygulamasını|penceresini|sekmesini)\b",
        "",
        remainder,
    )
    return not re.findall(r"[^\W_]+", remainder)


def clean_web_search_query(raw_query: str) -> str:
    """Strip spoken wrapper phrases ('Google'da ... araştır/araçtır/arat/ara') from search queries."""
    q = raw_query.strip().strip("\"'“”‘’")
    if not q:
        return ""
    # Strip optional leading wake phrase
    q = re.sub(
        r"^(?:(?:hey|ey|hei|hi|hay)\s+)?(?:khaos|khoas|kaos|keos)[\s,.:;!-]*",
        "",
        q,
        flags=re.IGNORECASE,
    )
    # Strip leading search engine qualifier (e.g. "Google'da ", "Google'a ", "Wikipedia'da ")
    q = re.sub(
        r"^(?:google|gugıl|wikipedia|vikipedi|internet|web)(?:['’]?(?:da|de|ta|te|a|e|dan|den|tan|ten))?(?:\s+(?:üzerinden|üzerinde))?\s+",
        "",
        q,
        flags=re.IGNORECASE,
    )
    # Strip trailing polite search verb phrases
    stripped_end = re.sub(
        r"\s+(?:(?:diye\s+)?(?:araştırır|aratır|arar|bakar|yazar)\s+m[ıiuü]s[ıiuü]n(?:\s+lütfen)?|"
        r"(?:diye\s+)?(?:araştır|araçtır|araştırın|araştırsana|arat|aratın|aratsana|ara|arayın|arasana|yaz|yazın|yazsana|bul|bulsana)(?:\s+lütfen)?)"
        r"[\s.!?]*$",
        "",
        q,
        flags=re.IGNORECASE,
    ).strip(" ,.!?:;\"'")
    if stripped_end:
        q = stripped_end
    return q.strip(" ,.!?:;\"'")


def _extract_direct_google_search(text: str) -> str | None:
    """Extract clean query when user explicitly asks 'Google'da/Google'a <X> ara/araştır/yaz'."""
    lowered = turkish_lower(text).strip()
    if "google" not in lowered and "gugıl" not in lowered:
        return None
    if "kapat" in lowered:
        return None
    has_search_verb = bool(
        re.search(
            r"\b(?:araştır|araçtır|araştırır|arat|aratır|ara|arar|yaz|yazar|bul)\b",
            lowered,
        )
    )
    has_locative = bool(
        re.search(r"\b(?:google|gugıl)(?:['’]?(?:da|de|ta|te|a|e|dan|den))\b", lowered)
    )
    if not (has_search_verb and has_locative):
        return None
    cleaned = clean_web_search_query(text)
    if not cleaned or turkish_lower(cleaned) in {"google", "gugıl", "aç", "ac"}:
        return None
    return cleaned


def _youtube_close_request(text: str) -> bool:
    """Detect commands asking to close YouTube (e.g. 'YouTube'u kapat')."""
    lowered = turkish_lower(text)
    if "youtube" not in lowered or "kapat" not in lowered:
        return False
    remainder = re.sub(r"\bhey\s+khaos\b", "", lowered)
    remainder = re.sub(r"youtube(?:['’]?(?:u|yu|da|de|dan|den))?", "", remainder)
    remainder = re.sub(
        r"\b(?:kapat|kapatır|kapatabilir|kapatabilirsin|kapatsana|mısın|misin|lütfen|bi|bir|sekmesini|sayfasını|uygulamasını)\b",
        "",
        remainder,
    )
    return not re.findall(r"[^\W_]+", remainder)


_TR_FOLD_MAP = str.maketrans("çğıöşü", "cgiosu")

_SHUTDOWN_TARGET_WORDS = frozenset(
    {
        "bilgisayar",
        "bilgisayarı",
        "pc",
        "pcyi",
        "sistem",
        "sistemi",
        "laptop",
        "laptopu",
        "cihaz",
        "cihazı",
        "makine",
        "makineyi",
    }
)

_WHATSAPP_META_WORDS = frozenset(
    {
        "hey",
        "ey",
        "hei",
        "khaos",
        "khoas",
        "kaos",
        "keos",
        "whatsapp",
        "whatsappta",
        "whatsapptan",
        "üzerinden",
        "adlı",
        "isimli",
        "kişiye",
        "kişisine",
        "kullanıcısına",
        "mesaj",
        "mesajı",
        "mesajını",
        "gönder",
        "gönderebilir",
        "gönderir",
        "göndersene",
        "yolla",
        "yollayabilir",
        "yollar",
        "yaz",
        "yazabilir",
        "yazar",
        "yazsana",
        "at",
        "atabilir",
        "atar",
        "atsana",
        "mısın",
        "misin",
        "musun",
        "müsün",
        "lütfen",
        "bir",
        "bi",
        "ta",
        "te",
        "da",
        "de",
        "tan",
        "ten",
        "dan",
        "den",
        "e",
        "a",
        "ye",
        "ya",
        "ne",
        "na",
    }
)


def _fold_tr(text: str) -> str:
    return turkish_lower(text).strip().translate(_TR_FOLD_MAP)


def _resolve_contact_local(query: str, contacts: dict[str, str]) -> tuple[str, str] | None:
    """Match a contact name against saved contacts using exact, folded, prefix, substring, or fuzzy rules."""
    raw_q = query.strip()
    cleaned_q = re.sub(r"['’](?:e|a|ye|ya|ne|na|den|dan|ten|tan)$", "", raw_q, flags=re.IGNORECASE)
    bare_suffix_q = cleaned_q
    if len(cleaned_q) >= 5 and cleaned_q == raw_q:
        stem = re.sub(r"(?:ye|ya|ne|na|den|dan|ten|tan|e|a)$", "", cleaned_q, flags=re.IGNORECASE)
        if len(stem) >= 3:
            bare_suffix_q = stem
    for candidate_q in dict.fromkeys((raw_q, cleaned_q, bare_suffix_q)):
        q_lower = turkish_lower(candidate_q).strip()
        q_folded = _fold_tr(candidate_q)
        if not q_lower:
            continue

        items = list(contacts.items())
        for name, phone in items:
            if turkish_lower(name).strip() == q_lower:
                return name, phone

        folded_exact = [(name, phone) for name, phone in items if _fold_tr(name) == q_folded]
        if len(folded_exact) == 1:
            return folded_exact[0]
        if len(folded_exact) > 1:
            names = ", ".join(n for n, _ in folded_exact[:5])
            raise ValueError(
                f"Rehberde '{candidate_q}' ile eşleşen birden fazla kişi var: {names}. Hangisini kastettin?"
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
                f"Rehberde '{candidate_q}' ile eşleşen birden fazla kişi var: {names}. Hangisini kastettin?"
            )

        substring_matches = [(name, phone) for name, phone in items if q_folded in _fold_tr(name)]
        if len(substring_matches) == 1:
            return substring_matches[0]
        if len(substring_matches) > 1:
            names = ", ".join(n for n, _ in substring_matches[:5])
            raise ValueError(
                f"Rehberde '{candidate_q}' ile eşleşen birden fazla kişi var: {names}. Hangisini kastettin?"
            )

        # Safe fuzzy fallback for minor STT vowel/consonant slips (e.g. 'izgi' -> 'ezgi')
        if len(q_folded) >= 4 and items:
            scored: list[tuple[float, tuple[str, str]]] = []
            for name, phone in items:
                folded_name = _fold_tr(name)
                best_for_contact = SequenceMatcher(None, q_folded, folded_name).ratio()
                for tok in folded_name.split():
                    if len(tok) >= 3:
                        best_for_contact = max(best_for_contact, SequenceMatcher(None, q_folded, tok).ratio())
                if best_for_contact >= 0.75:
                    scored.append((best_for_contact, (name, phone)))
            if scored:
                scored.sort(key=lambda pair: pair[0], reverse=True)
                best_ratio, best_item = scored[0]
                if len(scored) == 1 or (best_ratio - scored[1][0]) >= 0.10:
                    return best_item
    return None


def _load_local_core_contacts() -> dict[str, str] | None:
    """Fallback read of saved contacts from Core config.json if Core RPC is unreachable."""
    try:
        cfg_path = get_config_dir() / "config.json"
        if not cfg_path.is_file():
            return None
        raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        contacts = raw.get("contacts")
        if not isinstance(contacts, dict):
            return None
        return {str(k): str(v) for k, v in contacts.items() if k and v}
    except Exception:
        return None


def _recover_contact_from_user_text(
    raw_contact: str,
    user_text: str,
    contacts: dict[str, str],
) -> tuple[str, str] | None:
    """Recover exact contact when LLM strips Turkish suffix (e.g. 'abime' -> 'abi' when 'abim' is saved)."""
    raw_folded = _fold_tr(raw_contact)
    if not raw_folded or not user_text:
        return None
    for tok in re.findall(r"[^\W_]+", user_text):
        tok_folded = _fold_tr(tok)
        if len(tok_folded) > len(raw_folded) and tok_folded.startswith(raw_folded):
            try:
                match = _resolve_contact_local(tok, contacts)
            except ValueError:
                continue
            if match is not None:
                return match
    return None


def _summarize_tool_results_fallback(last_tool_results: list[tuple[ToolCall, dict[str, Any]]]) -> str:
    """Produce a concise deterministic Turkish summary when round-2 LLM summary is skipped."""
    if not last_tool_results:
        return "İşlem tamamlandı."
    tc, res = last_tool_results[-1]
    data = res.get("data") if isinstance(res.get("data"), dict) else res
    if not isinstance(data, dict):
        return "İşlem tamamlandı."

    action = tc.name.replace("__", ".")
    if action == "apps.open":
        app = str(data.get("name") or data.get("app") or tc.arguments.get("name") or "Uygulama")
        return f"{app} açıldı."
    if action == "apps.close":
        app = str(data.get("name") or data.get("app") or tc.arguments.get("name") or "Uygulama")
        return f"{app} kapatıldı."
    if action == "volume.get" and "level" in data:
        return f"Ses seviyesi yüzde {data['level']}."
    if action == "volume.set" and "level" in data:
        return f"Ses yüzde {data['level']}."
    if action == "media.stop":
        return "Durduruldu."
    if action == "window.list":
        wins = [str(w.get("title") or "").strip() for w in (data.get("windows") or []) if isinstance(w, dict)]
        wins = [w for w in wins if w]
        return f"Açık pencereler: {', '.join(wins[:5])}." if wins else "Açık pencere bulunamadı."
    if action in {"memory.search", "memory.recent"}:
        items = data.get("items") or data.get("memories") or []
        texts = [str(it.get("content") or it.get("title") or "").strip() for it in items if isinstance(it, dict)]
        texts = [t for t in texts if t]
        return clean_spoken_reply(" ".join(texts[:2]), max_chars=260) if texts else "İlgili kayıt bulunamadı."
    if action == "whatsapp.contacts_list":
        cnt = data.get("count", len(data.get("contacts") or []))
        return f"Rehberde {cnt} kişi var."
    if action == "weather.get":
        req_day = str(data.get("requested_day") or "today").lower()
        if req_day == "tomorrow" and data.get("summary_tomorrow"):
            return str(data["summary_tomorrow"])
        if data.get("summary_today"):
            return str(data["summary_today"])
    return "İşlem tamamlandı."


def _whatsapp_missing_message_body(user_text: str, raw_contact: str, matched_contact: str) -> bool:
    """Return True when the user asked to message someone on WhatsApp without specifying what to say."""
    tokens = [turkish_lower(t) for t in re.findall(r"[^\W_]+", user_text)]
    contact_stems = {
        _fold_tr(tok)
        for src in (raw_contact, matched_contact)
        for tok in re.findall(r"[^\W_]+", src)
        if len(tok) >= 2
    }
    remaining: list[str] = []
    for tok in tokens:
        if tok in _WHATSAPP_META_WORDS:
            continue
        folded_tok = _fold_tr(tok)
        if any(folded_tok == stem or (len(stem) >= 3 and folded_tok.startswith(stem)) for stem in contact_stems):
            continue
        remaining.append(tok)
    return len(remaining) == 0


def _power_action_supported(action_name: str, user_text: str) -> bool:
    """Prevent garbled app-close transcripts from accidentally triggering PC shutdown/sleep."""
    tokens = {turkish_lower(t) for t in re.findall(r"[^\W_]+", user_text)}
    if action_name == "system.shutdown":
        return bool(tokens & _SHUTDOWN_TARGET_WORDS)
    if action_name == "system.sleep":
        return bool(tokens & (_SHUTDOWN_TARGET_WORDS | {"uyku", "uykuya", "uyut"}))
    return True


def _youtube_query_supported(query: str, user_text: str) -> bool:
    """Reject video names that are absent from the user's actual command."""
    ignore = {"youtube", "video", "videoyu", "şarkı", "şarkıyı", "müzik", "aç", "çal", "oynat"}
    words = [w for w in re.findall(r"[^\W_]+", turkish_lower(query)) if w not in ignore and len(w) > 2]
    user_words = set(re.findall(r"[^\W_]+", turkish_lower(user_text)))
    return bool(words) and sum(w in user_words for w in words) >= max(1, (len(words) + 1) // 2)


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
    "tamamlandı",
    "gerçekleştirildi",
    "başlatıldı",
    "yaptım",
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

    # Pattern B2: Python-style tool("val") or tool(key="val")
    py_match = re.match(
        r"^`?([A-Za-z0-9_.-]+)`?\(\s*(?:([A-Za-z_][A-Za-z0-9_]*)\s*=\s*)?(.+?)\s*\)\s*;?$",
        stripped,
        re.DOTALL,
    )
    if py_match:
        raw_name, kw_name, raw_val = py_match.group(1), py_match.group(2), py_match.group(3).strip()
        resolved = _resolve_spec_name(raw_name, specs_by_encoded)
        if resolved is not None:
            spec_name, spec = resolved
            val: Any = None
            parsed_ok = False
            try:
                val = json.loads(raw_val)
                parsed_ok = True
            except json.JSONDecodeError:
                if len(raw_val) >= 2 and raw_val[0] == raw_val[-1] and raw_val[0] in {"'", '"'}:
                    val = raw_val[1:-1]
                    parsed_ok = True
            if parsed_ok and not isinstance(val, (dict, list)):
                required = list(spec.parameters.get("required") or [])
                props = list((spec.parameters.get("properties") or {}).keys())
                target_key = kw_name or (required[0] if len(required) == 1 else (props[0] if len(props) == 1 else None))
                if target_key and target_key in props:
                    args = {target_key: val}
                    if all(req in args for req in required):
                        return ToolCall(id="text-fallback-0", name=spec_name, arguments=args)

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


_RAW_TOOL_SYNTAX_RE = re.compile(
    r"^[`'\"]*(?:"
    r"[A-Za-z0-9_]+__[A-Za-z0-9_]+(?:\s*(?:\(.*\)|\{.*\}))?"
    r"|[A-Za-z0-9_]+\.[A-Za-z0-9_]+\s*(?:\(.*\)|\{.*\})"
    r"|\{.*\"name\"\s*:.*\}"
    r")[`'\";.\s]*$",
    re.DOTALL,
)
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


def clean_spoken_reply(text: str, *, max_chars: int = 95) -> str:
    """Keep spoken TTS replies short by removing URLs, markdown, and trailing filler."""
    cleaned = _MD_LINK_RE.sub("", text)
    cleaned = _BARE_URL_RE.sub("", cleaned)
    cleaned = re.sub(r"\b[A-Za-z0-9_]+__[A-Za-z0-9_]+\b(?:\s*\{[^}]*\})?", "", cleaned)
    cleaned = re.sub(r"[`*#{}]+", "", cleaned)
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
    if len(kept) > 1 and sum(len(p) for p in kept) > max_chars:
        if max_chars <= 95:
            return kept[0]
        trimmed_parts: list[str] = []
        total = 0
        for p in kept:
            if trimmed_parts and total + len(p) > max_chars:
                break
            trimmed_parts.append(p)
            total += len(p) + 1
        return " ".join(trimmed_parts).strip()
    return " ".join(kept).strip()


def _brain_native_specs(*, include_vision: bool = True) -> list[ToolSpec]:
    """Build ToolSpec definitions for Brain-local Memory, Vision, and Google Workspace tools."""
    specs: list[ToolSpec] = [
        ToolSpec(
            action_name="memory.save",
            name_encoded=encode_name("memory.save"),
            description="Save a persistent note, task, or fact into local SQLite memory.",
            parameters={
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "Text to remember."},
                    "kind": {
                        "type": "string",
                        "enum": ["note", "task", "fact"],
                        "description": "Entry type: note, task, or fact.",
                    },
                    "title": {"type": "string", "description": "Optional short title."},
                    "tags": {"type": "string", "description": "Optional space-separated keywords."},
                },
                "required": ["content"],
            },
            dangerous=False,
        ),
        ToolSpec(
            action_name="memory.search",
            name_encoded=encode_name("memory.search"),
            description="Search past interactions, saved notes, tasks, and facts in local SQLite FTS5 memory.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Keywords to search."},
                    "kind": {
                        "type": "string",
                        "description": "Optional filter: note, task, fact, or episode.",
                    },
                    "limit": {"type": "integer", "description": "Max items to return (default 8)."},
                },
                "required": ["query"],
            },
            dangerous=False,
        ),
        ToolSpec(
            action_name="memory.recent",
            name_encoded=encode_name("memory.recent"),
            description="List recent voice/text interactions and notes from today or yesterday.",
            parameters={
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "description": "Lookback days (default 2)."},
                    "kind": {"type": "string", "description": "Optional filter: episode, note, task, fact."},
                    "limit": {"type": "integer", "description": "Max items to return (default 12)."},
                },
            },
            dangerous=False,
        ),
        ToolSpec(
            action_name="memory.delete",
            name_encoded=encode_name("memory.delete"),
            description="Delete a specific memory item by numeric ID.",
            parameters={
                "type": "object",
                "properties": {
                    "memory_id": {"type": "integer", "description": "Numeric ID of memory row."},
                },
                "required": ["memory_id"],
            },
            dangerous=False,
        ),
        ToolSpec(
            action_name="google.mail_summary",
            name_encoded=encode_name("google.mail_summary"),
            description="Fetch recent/unread Gmail emails (sender, subject, snippet) to summarize for the user.",
            parameters={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Max emails (default 8)."},
                    "unread_only": {"type": "boolean", "description": "Unread emails only (default true)."},
                },
            },
            dangerous=False,
        ),
        ToolSpec(
            action_name="google.calendar_today",
            name_encoded=encode_name("google.calendar_today"),
            description="Fetch upcoming Google Calendar events for today or next N days.",
            parameters={
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "description": "Days ahead (default 1)."},
                },
            },
            dangerous=False,
        ),
        ToolSpec(
            action_name="google.daily_briefing",
            name_encoded=encode_name("google.daily_briefing"),
            description="Compile daily briefing combining Google Calendar events, unread Gmail, and open local tasks/notes.",
            parameters={
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "description": "Calendar horizon in days (default 1)."},
                },
            },
            dangerous=False,
        ),
        ToolSpec(
            action_name="weather.get",
            name_encoded=encode_name("weather.get"),
            description="Get live weather and multi-day Turkish forecast (today, tomorrow, week) for a city or default location.",
            parameters={
                "type": "object",
                "properties": {
                    "city": {"type": "string", "description": "City name (optional; uses configured city when omitted)."},
                    "day": {
                        "type": "string",
                        "enum": ["today", "tomorrow", "week"],
                        "description": "Forecast target: today, tomorrow, or week (default today).",
                    },
                    "days": {"type": "integer", "description": "Number of forecast days 2-7 (default 3)."},
                },
            },
            dangerous=False,
        ),
    ]
    if include_vision:
        specs.append(
            ToolSpec(
                action_name="vision.analyze_screen",
                name_encoded=encode_name("vision.analyze_screen"),
                description="Capture the current PC screen and visually analyze what is visible (errors, apps, text, images).",
                parameters={
                    "type": "object",
                    "properties": {
                        "question": {
                            "type": "string",
                            "description": "What the user asked about the screen.",
                        },
                    },
                    "required": ["question"],
                },
                dangerous=False,
            )
        )
    return specs


_BRAIN_NATIVE_ACTION_NAMES = frozenset(
    {
        "memory.save",
        "memory.search",
        "memory.recent",
        "memory.delete",
        "vision.analyze_screen",
        "google.mail_summary",
        "google.calendar_today",
        "google.daily_briefing",
        "weather.get",
    }
)
_EXTENDED_REPLY_ACTIONS = frozenset(
    {
        "vision.analyze_screen",
        "memory.search",
        "memory.recent",
        "google.mail_summary",
        "google.calendar_today",
        "google.daily_briefing",
        "weather.get",
    }
)


class Agent:
    """Orchestrates user turns, LLM tool calls, Core dispatch, and confirmations."""

    def __init__(
        self,
        core: CoreBridge,
        provider: LLMProvider,
        settings: BrainSettings,
        *,
        memory: MemoryStore | None = None,
        google: GoogleWorkspaceClient | None = None,
        weather: WeatherClient | None = None,
    ) -> None:
        self._core = core
        self._provider = provider
        self._settings = settings
        self._memory = memory if memory is not None else (MemoryStore() if settings.memory_enabled else None)
        self._google = google if google is not None else GoogleWorkspaceClient()
        self._weather = weather if weather is not None else WeatherClient(default_city=settings.weather_city)
        self._specs_by_encoded: dict[str, ToolSpec] = {}
        self._conversation: Conversation | None = None
        self._pending: PendingConfirmation | None = None
        self._pending_created_at: float = 0.0

    @property
    def memory(self) -> MemoryStore | None:
        """Local SQLite memory store, if enabled."""
        return self._memory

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
        """Fetch Core action schemas, attach Brain-native tools, and initialize the LLM conversation."""
        schemas = await self._core.list_actions()
        core_names = {str(s.get("name") or "") for s in schemas if isinstance(s, dict)}
        specs = build_tool_specs(schemas)
        native_specs = _brain_native_specs(include_vision=("system.capture_screen" in core_names))
        for nspec in native_specs:
            if nspec.action_name.startswith("memory.") and self._memory is None:
                continue
            if nspec.name_encoded not in {s.name_encoded for s in specs}:
                specs.append(nspec)
        self._specs_by_encoded = {spec.name_encoded: spec for spec in specs}
        self._conversation = self._provider.new_conversation(SYSTEM_PROMPT, specs)
        logger.info("Agent initialized with %d tools", len(specs))

    def _resolve_weather_city(self) -> str:
        """Read latest configured weather_city from brain.json so HUD city changes apply live."""
        try:
            cfg_path = get_brain_config_path()
            if cfg_path.is_file():
                raw = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
                city_val = str(raw.get("weather_city") or "").strip()
                if city_val:
                    return city_val
        except Exception:
            pass
        return self._settings.weather_city

    def _record_episode_safe(
        self,
        user_text: str,
        reply_text: str,
        tools: list[dict[str, Any]] | None = None,
    ) -> None:
        if self._memory is None or not user_text.strip() or not reply_text.strip():
            return
        try:
            self._memory.record_episode(user_text, reply_text, tools=tools)
        except Exception as exc:
            logger.debug("Memory episode save skipped: %s", exc)

    async def _execute_brain_tool(self, action_name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Execute Brain-local Memory, Vision, and Google Workspace tools."""
        if action_name == "memory.save":
            if self._memory is None:
                return {"ok": False, "error": {"code": "disabled", "message": "Yerel hafıza devre dışı."}}
            saved = self._memory.save(
                str(args.get("content") or ""),
                kind=str(args.get("kind") or "note"),
                title=str(args.get("title") or ""),
                tags=str(args.get("tags") or ""),
            )
            return {"ok": True, "data": saved}

        if action_name == "memory.search":
            if self._memory is None:
                return {"ok": False, "error": {"code": "disabled", "message": "Yerel hafıza devre dışı."}}
            q_val = str(args.get("query") or "")
            k_val = str(args.get("kind") or "")
            lim_val = int(args.get("limit") or 8)
            hits = self._memory.search(q_val, kind=k_val, limit=lim_val)
            if not hits and k_val:
                hits = self._memory.search(q_val, kind="", limit=lim_val)
            return {"ok": True, "data": {"count": len(hits), "items": hits}}

        if action_name == "memory.recent":
            if self._memory is None:
                return {"ok": False, "error": {"code": "disabled", "message": "Yerel hafıza devre dışı."}}
            hits = self._memory.recent(
                days=int(args.get("days") or 2),
                kind=str(args.get("kind") or ""),
                limit=int(args.get("limit") or 12),
            )
            return {"ok": True, "data": {"count": len(hits), "items": hits}}

        if action_name == "memory.delete":
            if self._memory is None:
                return {"ok": False, "error": {"code": "disabled", "message": "Yerel hafıza devre dışı."}}
            deleted = self._memory.delete(int(args.get("memory_id") or 0))
            return {"ok": True, "data": {"deleted": deleted}}

        if action_name == "vision.analyze_screen":
            question = str(args.get("question") or "Ekranda ne var? Kısa ve net Türkçe açıkla.").strip()
            cap = await self._core.call("system.capture_screen", {"max_width": 1280})
            if not cap.get("ok"):
                return cap
            data = cap.get("data") or {}
            b64 = str(data.get("image_b64") or "")
            mime = str(data.get("mime_type") or "image/png")
            if not b64:
                return {"ok": False, "error": {"code": "capture_empty", "message": "Ekran görüntüsü alınamadı."}}
            if not hasattr(self._provider, "analyze_image"):
                return {
                    "ok": False,
                    "error": {"code": "unsupported", "message": "Etkin yapay zekâ sağlayıcısı görsel analizi desteklemiyor."},
                }
            analysis = await self._provider.analyze_image(question, b64, mime_type=mime)
            return {
                "ok": True,
                "data": {
                    "analysis": analysis,
                    "width": data.get("width"),
                    "height": data.get("height"),
                },
            }

        if action_name == "google.mail_summary":
            res = await self._google.list_messages(
                limit=int(args.get("limit") or 8),
                unread_only=bool(args.get("unread_only", True)),
            )
            return {"ok": True, "data": res}

        if action_name == "google.calendar_today":
            res = await self._google.list_calendar_events(
                days=int(args.get("days") or 1),
            )
            return {"ok": True, "data": res}

        if action_name == "google.daily_briefing":
            days = int(args.get("days") or 1)
            cal = await self._google.list_calendar_events(days=days)
            mail = await self._google.list_messages(limit=6, unread_only=True)
            tasks = self._memory.list_open_tasks_and_notes(limit=8) if self._memory is not None else []
            weather_info: dict[str, Any] | None = None
            try:
                weather_info = await self._weather.get_forecast(city=self._resolve_weather_city(), days=2)
            except Exception as exc:
                logger.debug("Briefing weather fetch skipped: %s", exc)
            return {
                "ok": True,
                "data": {
                    "calendar": cal,
                    "mail": mail,
                    "open_notes_and_tasks": tasks,
                    "weather": weather_info,
                },
            }

        if action_name == "weather.get":
            city_arg = str(args.get("city") or "").strip() or self._resolve_weather_city()
            day_arg = str(args.get("day") or "today").strip().lower()
            if day_arg not in {"today", "tomorrow", "week"}:
                day_arg = "today"
            try:
                req_days = 5 if day_arg == "week" else max(2, int(args.get("days") or 3))
            except (TypeError, ValueError):
                req_days = 3
            try:
                forecast = await self._weather.get_forecast(city=city_arg, days=req_days)
            except Exception as exc:
                detail = str(exc).strip() or exc.__class__.__name__
                logger.warning("Weather fetch failed for city=%r: %s", city_arg, detail)
                return {
                    "ok": False,
                    "error": {
                        "code": "weather_unavailable",
                        "message": f"Hava durumu şu an alınamadı: {detail}",
                    },
                }
            return {"ok": True, "data": {**forecast, "requested_day": day_arg}}

        return {"ok": False, "error": {"code": "unknown_action", "message": f"Unknown Brain action: {action_name}"}}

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
                    if pending.action_name in {"apps.open", "apps.close"} and isinstance(params.get("name"), str):
                        params["name"] = _normalize_app_name(params["name"])
                    logger.info("Executing confirmed dangerous action: %s", pending.action_name)
                    result = await self._core.call(pending.action_name, params)
                    if result.get("ok"):
                        data = result.get("data")
                        if pending.action_name == "whatsapp.send_message":
                            if isinstance(data, dict) and data.get("sent") is True and data.get("verified") is True:
                                self._record_episode_safe(
                                    f"Onay: {pending.label}",
                                    "Mesaj gönderildi.",
                                    [{"action": pending.action_name, "ok": True}],
                                )
                                return "Mesaj gönderildi."
                            return "Mesajın gönderildiğini doğrulayamadım. WhatsApp sohbetini kontrol et."
                        if pending.action_name == "window.close_active":
                            self._record_episode_safe(
                                f"Onay: {pending.label}",
                                "Pencere kapatıldı.",
                                [{"action": pending.action_name, "ok": True}],
                            )
                            return "Pencere kapatıldı."
                        if pending.action_name == "apps.close":
                            app_name = str(pending.params.get("name") or "Uygulama")
                            if isinstance(data, dict) and data.get("closed_count") == 0:
                                return f"{app_name} açık görünmüyor."
                            self._record_episode_safe(
                                f"Onay: {pending.label}",
                                f"{app_name} kapatıldı.",
                                [{"action": pending.action_name, "ok": True}],
                            )
                            return f"{app_name} kapatıldı."
                        done_msg = f"{pending.label} işlemi başlatıldı."
                        self._record_episode_safe(
                            f"Onay: {pending.label}",
                            done_msg,
                            [{"action": pending.action_name, "ok": True}],
                        )
                        return done_msg
                    err = result.get("error") or {}
                    msg = err.get("message") or "Bilinmeyen hata"
                    logger.error("Confirmed action '%s' failed: %s", pending.action_name, msg)
                    if err.get("code") == "unverified":
                        return str(msg)
                    return f"İşlem başarısız oldu: {msg}"
                except Exception as exc:
                    detail = str(exc).strip() or exc.__class__.__name__
                    logger.error("Confirmed action '%s' raised error: %s", pending.action_name, detail)
                    return f"İşlem başarısız oldu: {detail}"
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
        last_tool_results: list[tuple[ToolCall, dict[str, Any]]] = []
        executed_trace: list[dict[str, Any]] = []
        try:
            if _youtube_home_request(text):
                result = await self._core.call("apps.open", {"name": "youtube"})
                reply = "YouTube açıldı." if result.get("ok") else "YouTube açılamadı."
                if result.get("ok"):
                    self._record_episode_safe(text, reply, [{"action": "apps.open", "name": "youtube"}])
                return reply
            from khaos_brain.audio.wakeword import is_session_close_command

            if is_session_close_command(text):
                return "Tamam, beklemedeyim."
            if _youtube_close_request(text):
                focus_res = await self._core.call("window.focus", {"query": "youtube"})
                if focus_res.get("ok"):
                    await self._core.call("keyboard.hotkey", {"keys": ["ctrl", "w"]})
                    self._record_episode_safe(text, "YouTube kapatıldı.", [{"action": "window.focus", "query": "youtube"}])
                    return "YouTube kapatıldı."
                await self._core.call("media.stop", {})
                return "YouTube açık görünmüyor."
            if (
                _google_close_request(text)
                and "apps__close" in self._specs_by_encoded
                and not self._specs_by_encoded["apps__close"].dangerous
            ):
                close_res = await self._core.call("apps.close", {"name": "chrome"})
                if close_res.get("ok"):
                    closed_cnt = (close_res.get("data") or {}).get("closed_count")
                    if closed_cnt == 0:
                        return "Chrome açık görünmüyor."
                    self._record_episode_safe(text, "Chrome kapatıldı.", [{"action": "apps.close", "name": "chrome"}])
                    return "Chrome kapatıldı."
                return "Chrome kapatılamadı."
            direct_q = _extract_direct_google_search(text)
            if direct_q and "web__search" in self._specs_by_encoded:
                s_res = await self._core.call("web.search", {"query": direct_q, "engine": "google"})
                if s_res.get("ok"):
                    reply = f"Google'da {direct_q} arandı."
                    self._record_episode_safe(text, reply, [{"action": "web.search", "query": direct_q}])
                    return reply
                return "Google araması açılamadı."
            for _ in range(self._settings.max_tool_rounds):
                response = await self._conversation.generate()
                tool_calls = list(response.tool_calls or [])
                if not tool_calls and response.text:
                    recovered = _parse_text_tool_call(response.text, self._specs_by_encoded)
                    if recovered is not None:
                        logger.info("Recovered bare tool call from text reply: %s", recovered.name)
                        tool_calls = [recovered]

                if not tool_calls:
                    if response.text and _RAW_TOOL_SYNTAX_RE.match(response.text.strip()):
                        if not used_any_tool and not nudged_tool_retry:
                            nudged_tool_retry = True
                            logger.info(
                                "LLM emitted unresolvable tool syntax (%r); nudging once.",
                                response.text,
                            )
                            self._conversation.add_user(
                                "Böyle bir araç yok ve düz metin olarak kod yazdın. "
                                "Mevcut araçlardan uygun olanı tool call olarak çağır ya da çok kısa Türkçe cevap ver."
                            )
                            continue
                        return "Anlayamadım, tekrar söyler misin?"
                    if last_tool_results:
                        failures = [r for _, r in last_tool_results if not r.get("ok")]
                        if failures:
                            message = str((failures[0].get("error") or {}).get("message") or "İşlem başarısız oldu.")
                            if "Unknown app alias:" in message:
                                return "Uygulama adını anlayamadım, lütfen tekrar söyler misin?"
                            return f"İşlem başarısız oldu: {message}"
                        youtube_results = [r.get("data") or {} for tc, r in last_tool_results if tc.name == "web__youtube_play"]
                        if youtube_results:
                            yt_reply = (
                                "Video bağlantısı açıldı." if youtube_results[-1].get("method") == "direct_video"
                                else "YouTube arama sonuçları açıldı; video seçilemedi."
                            )
                            self._record_episode_safe(text, yt_reply, executed_trace)
                            return yt_reply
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
                    if not used_any_tool and _looks_like_unexecuted_action_claim(text, response.text or ""):
                        return "İşlemi gerçekleştiremedim."
                    if response.text:
                        extended = any(
                            str(t.get("action") or "") in _EXTENDED_REPLY_ACTIONS
                            for t in executed_trace
                        )
                        cleaned = clean_spoken_reply(response.text, max_chars=280 if extended else 95)
                        final_reply = cleaned or "Tamamlandı."
                        memory_read_only = bool(executed_trace) and all(
                            str(t.get("action") or "") in {"memory.search", "memory.recent"}
                            for t in executed_trace
                        )
                        if not memory_read_only:
                            self._record_episode_safe(text, final_reply, executed_trace)
                        return final_reply
                    if used_any_tool:
                        fallback_reply = _summarize_tool_results_fallback(last_tool_results)
                        memory_read_only = bool(executed_trace) and all(
                            str(t.get("action") or "") in {"memory.search", "memory.recent"}
                            for t in executed_trace
                        )
                        if not memory_read_only:
                            self._record_episode_safe(text, fallback_reply, executed_trace)
                        return fallback_reply
                    return "Anlayamadım, tekrar söyler misin?"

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
                        if spec.action_name in {"system.shutdown", "system.sleep"} and not _power_action_supported(
                            spec.action_name, text
                        ):
                            logger.info(
                                "Blocked unsupported '%s' call for user text: %r",
                                spec.action_name,
                                text,
                            )
                            return "Hangi uygulamayı kapatmamı istediğini anlayamadım, tekrar söyler misin?"

                        if spec.action_name == "whatsapp.send_message":
                            raw_contact = str(args.get("contact") or "").strip()
                            if not raw_contact:
                                return "Kime mesaj göndermemi istediğini anlayamadım."
                            matched_contact = raw_contact
                            if not any(ch.isdigit() for ch in raw_contact) and (
                                "whatsapp__contacts_list" in self._specs_by_encoded
                            ):
                                contacts_map: dict[str, str] | None = None
                                try:
                                    clist = await self._core.call("whatsapp.contacts_list", {})
                                    raw_items = (clist.get("data") or {}).get("contacts") if clist.get("ok") else None
                                    if isinstance(raw_items, list):
                                        contacts_map = {
                                            str(item["name"]): str(item["phone"])
                                            for item in raw_items
                                            if isinstance(item, dict) and item.get("name") and item.get("phone")
                                        }
                                except Exception as exc:
                                    logger.warning("Core whatsapp.contacts_list failed (%s); trying local fallback.", exc)

                                if contacts_map is None:
                                    contacts_map = _load_local_core_contacts()
                                if contacts_map is None:
                                    return (
                                        "Rehber doğrulanamadığı için güvenlik amacıyla WhatsApp mesajı "
                                        "başlatılmadı. Lütfen Core bağlantısını kontrol et."
                                    )

                                try:
                                    resolved = _resolve_contact_local(raw_contact, contacts_map)
                                except ValueError as exc:
                                    recovered = _recover_contact_from_user_text(raw_contact, text, contacts_map)
                                    if recovered is None:
                                        return str(exc)
                                    resolved = recovered
                                if resolved is None:
                                    resolved = _recover_contact_from_user_text(raw_contact, text, contacts_map)
                                if resolved is None:
                                    return f"Rehberde '{raw_contact}' adında bir kişi bulunamadı."
                                matched_contact = resolved[0]
                                args["contact"] = matched_contact
                            if _whatsapp_missing_message_body(text, raw_contact, matched_contact):
                                return f"{matched_contact} kişisine ne yazmamı istersin?"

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

                    if (
                        spec.action_name == "web.youtube_play"
                        or (spec.action_name == "web.search" and args.get("engine") == "youtube")
                    ) and not _youtube_query_supported(str(args.get("query") or ""), text):
                        logger.warning("Blocked unsupported YouTube query from LLM: %r", args.get("query"))
                        tool_results.append((tc, {"ok": False, "error": {
                            "code": "unsupported_query",
                            "message": "İstenen video adı komutta bulunamadı; hangi videoyu açmamı istediğini söyle.",
                        }}))
                        continue

                    if spec.action_name == "web.search" and isinstance(args.get("query"), str):
                        cleaned_sq = clean_web_search_query(args["query"])
                        if cleaned_sq:
                            args["query"] = cleaned_sq

                    if spec.action_name in {"apps.open", "apps.close"} and isinstance(args.get("name"), str):
                        args["name"] = _normalize_app_name(args["name"])

                    try:
                        if spec.action_name in _BRAIN_NATIVE_ACTION_NAMES:
                            result = await self._execute_brain_tool(spec.action_name, args)
                        else:
                            result = await self._core.call(spec.action_name, args)
                    except Exception as exc:
                        detail = str(exc).strip() or exc.__class__.__name__
                        logger.error("Tool call '%s' raised error: %s", spec.action_name, detail)
                        result = {"ok": False, "error": {"code": "core_error", "message": detail}}
                    if result.get("ok"):
                        executed_trace.append({"action": spec.action_name, "args": args})
                    tool_results.append((tc, result))

                self._conversation.add_tool_results(tool_results)
                last_tool_results = tool_results
                if pending_prompt is not None:
                    return pending_prompt

            return "İsteği tamamlayamadım."
        except LLMUnavailableError as exc:
            logger.warning("LLM unavailable: %s", exc)
            return str(exc)
        except LLMError as exc:
            logger.error("LLM error: %s", exc)
            err_str = str(exc)
            lower_err = err_str.lower()
            if "503" in err_str or "unavailable" in lower_err or "high demand" in lower_err:
                return "Yapay zekâ sunucusu şu an yoğun, lütfen birazdan tekrar dene."
            if "429" in err_str or "resource_exhausted" in lower_err or "quota" in lower_err:
                return "Yapay zekâ kullanım limiti geçici olarak doldu, birazdan tekrar dene."
            return "Yapay zekâ şu an yanıt veremedi, lütfen tekrar dene."
        finally:
            self._conversation.trim(self._settings.history_turns)
