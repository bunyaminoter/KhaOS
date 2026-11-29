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
- [x] `actions/` kayıt defteri ve 10 modül (`media`, `volume`, `mouse`, `keyboard`, `apps`, `system`, `web`, `window`, `clipboard`, `whatsapp` — toplam 41 aksiyon, 18 varsayılan uygulama alias'ı, hibrit WhatsApp rehber senkronizasyonu + arama fallback)
- [x] `server/` (`protocol.py`, `sessions.py`, `ws.py`, `udp.py`, `app.py`)
- [x] `scripts/cli_client.py`
- [x] Unit testler (`pytest`: 37/37 geçti) ve canlı duman testi (`/health`, `/status`, `--list`, `volume.get`, `system.stats`, `media.now_playing` Spotify verisiyle doğrulandı)

## Bilinen Durumlar ve Sınırlar (Faz 1)
- **Mouse/Klavye Enjeksiyonu Doğrulaması:** Ajanın izole/sandboxed kabuk oturumunda Windows UIPI/WindowStation kısıtı nedeniyle `GetCursorPos` ve `SendInput` Win32 Error 5 (`ERROR_ACCESS_DENIED`) döner; bu nedenle canlı fare hareketi ajan ortamında doğrulanamadı (anlamlı hata mesajı eklendi). Kullanıcının kendi etkileşimli PowerShell oturumunda `python -m khaos_core` + `scripts\cli_client.py mouse.move dx=50 dy=0` ile doğrulaması gerekir.
- **UIPI Kısıtı:** Yönetici (Administrator) yetkisiyle çalışan pencereler öndeyken normal yetkili `KhaOS Core` o pencereye input enjekte edemez.
- **Fare İvmesi:** `SendInput` bağıl fare hareketi Windows "İşaretçi hassasiyetini artır" ayarından etkilenir (Faz 3 touchpad kalibrasyonunda dikkate alınacak).

## Faz 2 — KhaOS Brain (Sesli Asistan & LLM)
- [x] `brain/` ayrı paket iskeleti (`khaos-brain` v0.1.0, `brain\.venv` izole kurulum)
- [x] `CoreClient` (WebSocket `client="brain"`, `list_actions` + `action`/`result` akışı)
- [x] `tools.py` (noktalı isimlerin `__` ile kodlanması, `confirm` alanının gizlenmesi, Gemini `sanitize_schema`)
- [x] LLM sağlayıcı soyutlaması (`OllamaProvider` varsayılan `qwen2.5:7b`, `GeminiProvider` `gemini-2.5-flash`, `FakeLLMProvider`) ve `Agent` Türkçe onay akışı
- [x] Wake-word (`"Hey KhaOS"` varsayılan `wake_mode="whisper"` enerji-tetikli sürekli dinleme + tek nefeste komut desteği; ayrıca `openWakeWord` `.onnx` modu ve push-to-talk `<ctrl>+<alt>+k`)
- [x] Yerel Türkçe/İngilizce STT (`faster-whisper` `large-v3-turbo`, `stt_beam_size=3`, uygulama/marka `initial_prompt` ve halüsinasyon filtresi; RTX 5050 CUDA `float16` doğrulandı — `ctranslate2` CUDA device count: 1; CPU `small` `int8` fallback hazır)
- [x] Doğal Türkçe TTS (`edge-tts` `tr-TR-EmelNeural` retry + Windows SAPI çevrimdışı fallback + `miniaudio` / `sounddevice`, `NullTTS` fallback)
- [x] Unit ve WebSocket entegrasyon testleri (`brain` `pytest`: 40/40 geçti; `core`: 37/37 geçti; `launcher`: 8/8 geçti) ve `scripts/stt_smoke.py` (`Edge-TTS` `'Hey KhaOS, ses seviyesini yüzde otuz yap'` → `WhisperSTT` CUDA üzerinde `Wake matched: True | Remainder: 'ses seviyesini %30 yap.'`)
- [x] Canlı Ollama (`0.40.19`, `qwen2.5:7b`) + `khaos_core` + `khaos_brain` uçtan uca duman testi (`--once "ses seviyesi kaç?"` → `volume.get` çağrısıyla `'Ses seviyesi 100%! Mute durumunu değiştirmek istiyor musun?'`; `--once "bilgisayarı kapat"` → kapatma çalıştırılmadan `'Bilgisayarı kapatma işlemi yapılacak. Onaylıyor musun?'`)
- [x] `launcher/` Windows System Tray & **Edge WebView2 (`pywebview`) Control Center** masaüstü uygulaması (`khaos-launcher` + PyInstaller `KhaOS.exe`, canlı AI Voice Orb HUD, CPU/RAM/Disk/GPU göstergeleri, sunucu & telefon bağlantı durumu, `errors.log` hata merkezi ve Oyun Modu GPU boşaltma — `pytest`: 8/8 geçti)

## Bilinen Durumlar ve Sınırlar (Faz 2)
- **Ollama Soğuk Başlangıç Süresi:** `qwen2.5:7b` ilk kez belleğe yüklenirken `llm_timeout_s` varsayılanı `120.0` saniyeye çıkarıldı; model sıcakken yanıt süresi ~0.4–1.6 sn aralığındadır.
- **Canlı Mikrofon / Hoparlör / Tepsi Menüsü:** Fiziksel mikrofon ve hoparlör akışı, sürekli `"Hey KhaOS"` dinlemesi ve Masaüstündeki `KhaOS.exe` tepsi menüsü etkileşimli masaüstü oturumunda kullanıcı tarafından doğrulanmalıdır (`sounddevice` sistemde 16 ses cihazı algılamıştır).

## Faz 3 — KhaOS Pulse (Flutter Mobil & Watch Fit 2 Köprüsü)
- [x] `pulse/` altında `flutter create` (Android `com.khaos.khaos_pulse`, `minSdk = 26`)
- [x] Düşük gecikmeli UDP Touchpad (`KH` ikili protokolü) + Jiroskop Air-Mouse (`sensors_plus`)
- [x] Android `MediaSession` + `VolumeProvider` ön plan servisi (`PulseMediaService.kt`) ile Huawei Watch Fit 2 medya & ses kontrol köprüsü
- [x] Brain HTTP köprüsü (`BrainHttpBridge`, `:8767`, `POST /ask`) + Android Bas-Konuş (`RecognizerIntent` `tr-TR`), tek tıkla telefon rehberi senkronizasyonu (`READ_CONTACTS` → `whatsapp.contacts_sync`) ve canlı sistem/uygulama durumu paneli
- [x] Test & Kurulum doğrulaması (`flutter test`: 3/3 geçti, `flutter analyze`: 0 sorun, `brain` `pytest`: 40/40 geçti, `core` `pytest`: 37/37 geçti, `launcher` `pytest`: 8/8 geçti, `app-debug.apk` derlendi ve `adb` ile telefona yüklendi)

## Bilinen Durumlar ve Sınırlar (Faz 3)
- **LAN & Güvenlik Duvarı:** Core sunucusu yerel ağ bağlantısı için `%APPDATA%\KhaOS\config.json` içinde `"host": "0.0.0.0"` olarak güncellendi. Telefondan canlı bağlantı öncesi Windows Güvenlik Duvarı'nda `8765/TCP`, `8766/UDP` ve `8767/TCP` portlarına izin verilmesi ve `KhaOS.exe`'nin yeniden başlatılması gerekir.
- **Canlı Cihaz Testi:** Touchpad/Air-Mouse akıcılığı, Watch Fit 2 medya tuşları ve uzaktan Bas-Konuş akışı fiziksel telefon + saat üzerinden kullanıcı tarafından doğrulanmalıdır.

## Faz 4 — KhaOS Link (Güvenlik & Ürünleştirme — Planlandı)
- [ ] QR kod ile kolay mobil eşleştirme ve `0.0.0.0` LAN yapılandırması
- [ ] Şifreli yerel ağ iletimi
- [x] Windows System Tray (sistem tepsisi) & Edge WebView2 Control Center masaüstü uygulaması ve başlangıç servisi (`launcher/` — `KhaOS.exe`)
