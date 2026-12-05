"""Stdlib-only Open-Meteo weather service with Turkish WMO mapping and 10-min TTL cache."""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.parse
import urllib.request
from datetime import date, datetime
from typing import Any, Callable

logger = logging.getLogger(__name__)

_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"

_TR_FOLD = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
_TR_WEEKDAYS = (
    "Pazartesi",
    "Salı",
    "Çarşamba",
    "Perşembe",
    "Cuma",
    "Cumartesi",
    "Pazar",
)

_TR_CITIES: dict[str, tuple[str, float, float]] = {
    "istanbul": ("İstanbul", 41.0082, 28.9784),
    "ankara": ("Ankara", 39.9334, 32.8597),
    "izmir": ("İzmir", 38.4237, 27.1428),
    "bursa": ("Bursa", 40.1885, 29.0610),
    "antalya": ("Antalya", 36.8969, 30.7133),
    "adana": ("Adana", 37.0000, 35.3213),
    "konya": ("Konya", 37.8746, 32.4932),
    "gaziantep": ("Gaziantep", 37.0662, 37.3833),
    "kayseri": ("Kayseri", 38.7312, 35.4787),
    "mersin": ("Mersin", 36.8121, 34.6415),
    "eskisehir": ("Eskişehir", 39.7767, 30.5206),
    "samsun": ("Samsun", 41.2867, 36.3300),
    "denizli": ("Denizli", 37.7765, 29.0864),
    "trabzon": ("Trabzon", 41.0027, 39.7168),
    "kocaeli": ("Kocaeli", 40.8533, 29.8815),
    "izmit": ("Kocaeli", 40.7654, 29.9408),
    "sakarya": ("Sakarya", 40.7569, 30.3783),
    "mugla": ("Muğla", 37.2153, 28.3636),
    "aydin": ("Aydın", 37.8560, 27.8416),
    "manisa": ("Manisa", 38.6191, 27.4289),
    "balikesir": ("Balıkesir", 39.6484, 27.8826),
    "tekirdag": ("Tekirdağ", 40.9833, 27.5167),
    "edirne": ("Edirne", 41.6771, 26.5557),
    "erzurum": ("Erzurum", 39.9043, 41.2679),
    "diyarbakir": ("Diyarbakır", 37.9144, 40.2306),
    "sanliurfa": ("Şanlıurfa", 37.1674, 38.7955),
    "malatya": ("Malatya", 38.3552, 38.3095),
    "van": ("Van", 38.5012, 43.3730),
    "hatay": ("Hatay", 36.2021, 36.1604),
    "sivas": ("Sivas", 39.7477, 37.0179),
    "kahramanmaras": ("Kahramanmaraş", 37.5858, 36.9371),
    "canakkale": ("Çanakkale", 40.1553, 26.4142),
    "rize": ("Rize", 41.0201, 40.5234),
}


def fold_city_key(name: str) -> str:
    """Normalize a Turkish city name into an ASCII lookup key."""
    folded = name.strip().replace("İ", "i").replace("I", "ı").translate(_TR_FOLD).lower()
    return " ".join(folded.split())


def wmo_to_turkish(code: int, is_day: bool = True) -> tuple[str, str]:
    """Map an Open-Meteo WMO code into (Turkish condition text, icon_key)."""
    if code == 0:
        return ("Açık", "sun" if is_day else "moon")
    if code == 1:
        return ("Az bulutlu", "partly" if is_day else "moon")
    if code == 2:
        return ("Parçalı bulutlu", "partly" if is_day else "cloud")
    if code == 3:
        return ("Kapalı", "cloud")
    if code in {45, 48}:
        return ("Sisli", "fog")
    if code in {51, 53, 55}:
        return ("Çiseleyen yağmur", "rain")
    if code in {56, 57}:
        return ("Dondurucu çiseleme", "rain")
    if code in {61, 63}:
        return ("Yağmurlu", "rain")
    if code == 65:
        return ("Kuvvetli yağmurlu", "rain")
    if code in {66, 67}:
        return ("Dondurucu yağmur", "rain")
    if code in {71, 73, 75, 77}:
        return ("Kar yağışlı", "snow")
    if code in {80, 81, 82}:
        return ("Sağanak yağışlı", "rain")
    if code in {85, 86}:
        return ("Kar sağanaklı", "snow")
    if code in {95, 96, 99}:
        return ("Gök gürültülü sağanak", "storm")
    return ("Değişken bulutlu", "cloud")


def _default_fetch_json(url: str, timeout_s: float = 7.0) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "KhaOS-HUD/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        parsed = json.loads(resp.read().decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {}


def _day_label(iso_date: str, index: int) -> str:
    if index == 0:
        return "Bugün"
    if index == 1:
        return "Yarın"
    try:
        return _TR_WEEKDAYS[date.fromisoformat(iso_date).weekday()]
    except ValueError:
        return iso_date


def _round_int(val: Any) -> int | None:
    if val is None:
        return None
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return None


def _build_summaries(city: str, current: dict[str, Any], daily: list[dict[str, Any]]) -> tuple[str, str]:
    now_temp = _round_int(current.get("temp_c"))
    now_cond = str(current.get("condition") or "").lower()
    today = daily[0] if daily else {}
    tomorrow = daily[1] if len(daily) > 1 else {}

    t_parts: list[str] = []
    if now_temp is not None:
        t_parts.append(f"{city}'da şu an hava {now_cond}, {now_temp} derece.")
    if today:
        t_cond = str(today.get("condition") or "").lower()
        t_max = _round_int(today.get("temp_max_c"))
        t_min = _round_int(today.get("temp_min_c"))
        line = f"Bugün {t_cond}"
        if t_max is not None and t_min is not None:
            line += f", {t_min}° / {t_max}°"
        prob = _round_int(today.get("precip_prob"))
        if prob is not None and prob >= 30:
            line += f", yağış %{prob}"
        t_parts.append(line + ".")
    summary_today = " ".join(t_parts).strip() or f"{city} hava durumu"

    if tomorrow:
        m_cond = str(tomorrow.get("condition") or "").lower()
        m_max = _round_int(tomorrow.get("temp_max_c"))
        m_min = _round_int(tomorrow.get("temp_min_c"))
        m_line = f"{city}'da yarın {m_cond}"
        if m_max is not None and m_min is not None:
            m_line += f", {m_min}° / {m_max}°"
        m_prob = _round_int(tomorrow.get("precip_prob"))
        if m_prob is not None and m_prob >= 30:
            m_line += f", yağış %{m_prob}"
        summary_tomorrow = m_line + "."
    else:
        summary_tomorrow = f"{city} için yarınki tahmin yok."

    return summary_today, summary_tomorrow


class WeatherService:
    """Thread-safe Open-Meteo weather fetcher & cache for KhaOS Control Center."""

    def __init__(
        self,
        *,
        fetch_json_fn: Callable[[str], dict[str, Any]] | None = None,
        cache_ttl_s: float = 600.0,
    ) -> None:
        self._fetch_json = fetch_json_fn or _default_fetch_json
        self._cache_ttl_s = cache_ttl_s
        self._lock = threading.Lock()
        self._geo_cache: dict[str, tuple[str, float, float]] = dict(_TR_CITIES)
        self._cache: dict[tuple[str, int], tuple[float, dict[str, Any]]] = {}

    def _resolve_city(self, city_name: str) -> tuple[str, float, float]:
        key = fold_city_key(city_name) or "istanbul"
        with self._lock:
            if key in self._geo_cache:
                return self._geo_cache[key]

        qs = urllib.parse.urlencode(
            {"name": city_name.strip(), "count": 1, "language": "tr", "format": "json"}
        )
        payload = self._fetch_json(f"{_GEOCODE_URL}?{qs}")
        results = payload.get("results") or []
        if not results:
            raise ValueError(f"'{city_name}' için şehir bulunamadı")
        top = results[0]
        resolved = (str(top.get("name") or city_name.strip()), float(top["latitude"]), float(top["longitude"]))
        with self._lock:
            self._geo_cache[key] = resolved
        return resolved

    def get_weather(
        self,
        city: str = "İstanbul",
        *,
        days: int = 3,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Return live + 3-day Turkish forecast, caching results for 10 minutes."""
        target_city = (city or "").strip() or "İstanbul"
        req_days = max(2, min(7, int(days or 3)))
        cache_key = (fold_city_key(target_city), req_days)

        now_mono = time.monotonic()
        if not force_refresh:
            with self._lock:
                entry = self._cache.get(cache_key)
                if entry is not None and (now_mono - entry[0]) < self._cache_ttl_s:
                    return dict(entry[1])

        try:
            display_city, lat, lon = self._resolve_city(target_city)
            qs = urllib.parse.urlencode(
                {
                    "latitude": lat,
                    "longitude": lon,
                    "current": (
                        "temperature_2m,relative_humidity_2m,apparent_temperature,"
                        "weather_code,wind_speed_10m,is_day"
                    ),
                    "daily": (
                        "weather_code,temperature_2m_max,temperature_2m_min,"
                        "precipitation_probability_max"
                    ),
                    "timezone": "auto",
                    "forecast_days": req_days,
                }
            )
            raw = self._fetch_json(f"{_FORECAST_URL}?{qs}")
        except Exception as exc:
            logger.debug("WeatherService fetch error for %r: %s", target_city, exc)
            return {
                "ok": False,
                "city": target_city,
                "error": str(exc).strip() or "Hava durumu alınamadı",
            }

        cur_raw = raw.get("current") or {}
        is_day = bool(cur_raw.get("is_day", 1))
        cur_code = int(cur_raw.get("weather_code", 0) or 0)
        cur_cond, cur_icon = wmo_to_turkish(cur_code, is_day=is_day)
        current = {
            "temp_c": round(float(cur_raw.get("temperature_2m", 0.0)), 1),
            "feels_like_c": round(float(cur_raw.get("apparent_temperature", 0.0)), 1),
            "humidity": int(cur_raw.get("relative_humidity_2m", 0) or 0),
            "wind_kmh": int(round(float(cur_raw.get("wind_speed_10m", 0.0) or 0.0))),
            "weather_code": cur_code,
            "condition": cur_cond,
            "icon": cur_icon,
            "is_day": is_day,
        }

        daily_raw = raw.get("daily") or {}
        dates = daily_raw.get("time") or []
        codes = daily_raw.get("weather_code") or []
        maxes = daily_raw.get("temperature_2m_max") or []
        mins = daily_raw.get("temperature_2m_min") or []
        probs = daily_raw.get("precipitation_probability_max") or []

        daily: list[dict[str, Any]] = []
        for idx, iso_date in enumerate(dates):
            d_code = int(codes[idx]) if idx < len(codes) and codes[idx] is not None else 0
            d_cond, d_icon = wmo_to_turkish(d_code, is_day=True)
            daily.append(
                {
                    "date": str(iso_date),
                    "day_label": _day_label(str(iso_date), idx),
                    "weather_code": d_code,
                    "condition": d_cond,
                    "icon": d_icon,
                    "temp_max_c": round(float(maxes[idx]), 1) if idx < len(maxes) and maxes[idx] is not None else None,
                    "temp_min_c": round(float(mins[idx]), 1) if idx < len(mins) and mins[idx] is not None else None,
                    "precip_prob": int(probs[idx]) if idx < len(probs) and probs[idx] is not None else 0,
                }
            )

        summary_today, summary_tomorrow = _build_summaries(display_city, current, daily)
        payload: dict[str, Any] = {
            "ok": True,
            "city": display_city,
            "current": current,
            "daily": daily,
            "summary_today": summary_today,
            "summary_tomorrow": summary_tomorrow,
            "updated_at": datetime.now().strftime("%H:%M"),
        }
        with self._lock:
            self._cache[cache_key] = (now_mono, payload)
        return dict(payload)
