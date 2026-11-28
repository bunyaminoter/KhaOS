# KhaOS İlerleme Takibi

## Faz 0 — Monorepo İskeleti
- [x] `C:\Projelerim\KhaOS` dizin yapısı (`core/`, `pulse/`, `docs/`)
- [x] `README.md`, `.gitignore`, `.editorconfig`
- [x] `docs/ARCHITECTURE.md` ve `docs/PROTOCOL.md`
- [x] `docs/PROGRESS.md` ve `docs/AI_HANDOFF.md`

## Faz 1 — KhaOS Core (PC Otomasyon Motoru + WS/UDP/REST)
- [x] `pyproject.toml` ve `khaos-core` paket iskeleti (`winrt-*` `[media]` extra dahil kuruldu)
- [x] `config.py` (`%APPDATA%\KhaOS\config.json`, `KHAOS_CONFIG_DIR`, otomatik güvenli token)
- [x] `backends/` soyutlama katmanı (`input_pynput` Win32 `SendInput` relative move, `audio_pycaw` tek COM thread, `media_winrt`, `system_win`, `fake`)
- [x] `actions/` kayıt defteri ve 6 modül (`media`, `volume`, `mouse`, `keyboard`, `apps`, `system` — toplam 27 aksiyon)
- [x] `server/` (`protocol.py`, `sessions.py`, `ws.py`, `udp.py`, `app.py`)
- [x] `scripts/cli_client.py`
- [x] Unit testler (`pytest`: 23/23 geçti) ve canlı duman testi (`/health`, `--list`, `volume.get`, `system.stats`, `media.now_playing` Spotify verisiyle doğrulandı)

## Bilinen Durumlar ve Sınırlar (Faz 1)
- **Mouse/Klavye Enjeksiyonu Doğrulaması:** Ajanın izole/sandboxed kabuk oturumunda Windows UIPI/WindowStation kısıtı nedeniyle `GetCursorPos` ve `SendInput` Win32 Error 5 (`ERROR_ACCESS_DENIED`) döner; bu nedenle canlı fare hareketi ajan ortamında doğrulanamadı (anlamlı hata mesajı eklendi). Kullanıcının kendi etkileşimli PowerShell oturumunda `python -m khaos_core` + `scripts\cli_client.py mouse.move dx=50 dy=0` ile doğrulaması gerekir.
- **UIPI Kısıtı:** Yönetici (Administrator) yetkisiyle çalışan pencereler öndeyken normal yetkili `KhaOS Core` o pencereye input enjekte edemez.
- **Fare İvmesi:** `SendInput` bağıl fare hareketi Windows "İşaretçi hassasiyetini artır" ayarından etkilenir (Faz 3 touchpad kalibrasyonunda dikkate alınacak).

## Faz 2 — KhaOS Brain (Sesli Asistan & LLM)
- [x] `brain/` ayrı paket iskeleti (`khaos-brain` v0.1.0, `brain\.venv` izole kurulum)
- [x] `CoreClient` (WebSocket `client="brain"`, `list_actions` + `action`/`result` akışı)
- [x] `tools.py` (noktalı isimlerin `__` ile kodlanması, `confirm` alanının gizlenmesi, Gemini `sanitize_schema`)
- [x] LLM sağlayıcı soyutlaması (`OllamaProvider` varsayılan `qwen2.5:7b`, `GeminiProvider` `gemini-2.5-flash`, `FakeLLMProvider`) ve `Agent` Türkçe onay akışı
- [x] Wake-word (`openWakeWord` — varsayılan `hey_jarvis`, özel `.onnx` yolu destekli; push-to-talk `<ctrl>+<alt>+k`)
- [x] Yerel Türkçe STT (`faster-whisper` `large-v3-turbo`, RTX 5050 CUDA `float16` doğrulandı — `ctranslate2` CUDA device count: 1; CPU `small` `int8` fallback hazır)
- [x] Doğal Türkçe TTS (`edge-tts` `tr-TR-EmelNeural` + `miniaudio` / `sounddevice`, `NullTTS` fallback)
- [x] Unit ve WebSocket entegrasyon testleri (`pytest`: 23/23 geçti) ve `scripts/stt_smoke.py` (`Edge-TTS` → `WhisperSTT` CUDA üzerinde `'Ses seviyesini %30 yap.'` olarak doğrulandı)
- [x] Canlı Ollama (`0.40.19`, `qwen2.5:7b`) + `khaos_core` + `khaos_brain` uçtan uca duman testi (`--once "ses seviyesi kaç?"` → `volume.get` çağrısıyla `'Ses seviyesi 100%! Mute durumunu değiştirmek istiyor musun?'`; `--once "bilgisayarı kapat"` → kapatma çalıştırılmadan `'Bilgisayarı kapatma işlemi yapılacak. Onaylıyor musun?'`)

## Bilinen Durumlar ve Sınırlar (Faz 2)
- **Ollama Soğuk Başlangıç Süresi:** `qwen2.5:7b` ilk kez belleğe yüklenirken varsayılan `llm_timeout_s=60.0` sınırını aşabilir; model sıcakken yanıt süresi ~0.4–1.6 sn aralığındadır (gerektiğinde `brain.json` içinden `llm_timeout_s` artırılabilir).
- **Canlı Mikrofon / Hoparlör / Global Hotkey:** Fiziksel mikrofon ve hoparlör akışı ile `<ctrl>+<alt>+k` global kısayolu etkileşimli masaüstü oturumunda kullanıcı tarafından doğrulanmalıdır (`sounddevice` sistemde 16 ses cihazı algılamıştır).
- **Özel "Hey KhaOS" Wake-Word:** `openWakeWord` hazır paketinde bulunmadığı için varsayılan `hey_jarvis` kullanılmaktadır; özel `.onnx` yolu `brain.json` içindeki `wake_word_model` ile verilebilir.

## Faz 3 — KhaOS Pulse (Flutter Mobil & Watch Fit 2 Köprüsü — Planlandı)
- [ ] `pulse/` altında `flutter create`
- [ ] Düşük gecikmeli UDP Touchpad + Air-Mouse (Jiroskop)
- [ ] Android `MediaSession` ile Huawei Watch Fit 2 medya kontrol köprüsü
- [ ] Uzaktan Bas-Konuş mikrofon akışı ve canlı sistem durumu paneli

## Faz 4 — KhaOS Link (Güvenlik & Ürünleştirme — Planlandı)
- [ ] QR kod ile kolay mobil eşleştirme ve `0.0.0.0` LAN yapılandırması
- [ ] Şifreli yerel ağ iletimi
- [ ] Windows System Tray (sistem tepsisi) uygulaması ve başlangıç servisi
