# KhaOS Brain

**KhaOS Brain**, KhaOS Core için Türkçe sesli asistan ve LLM tool-calling istemcisidir. Core sunucusuna WebSocket (`client="brain"`) üzerinden bağlanarak aksiyon şemalarını otomatik çeker ve kullanıcı komutlarını güvenli biçimde çalıştırır.

## Özellikler

- **Wake-word:** Varsayılan `"Hey KhaOS"` sürekli enerji-tetikli Whisper wake-word (`wake_mode: "whisper"` — sessizlikte GPU kullanmaz; tek nefeste *"Hey KhaOS, sesi yüzde otuz yap"* veya yalnızca *"Hey KhaOS"* → bip → komut; opsiyonel `--wake-mode openwakeword`)
- **Push-to-Talk:** Global kısayol (`<ctrl>+<alt>+k`)
- **Yerel Türkçe STT:** `faster-whisper` (`large-v3-turbo`, RTX GPU CUDA / otomatik CPU `small` `int8` fallback)
- **LLM Tool-Calling:**
  - **Ollama** (varsayılan, yerel ve çevrimdışı): `qwen2.5:7b`
  - **Gemini** (bulut): `gemini-2.5-flash` (`GEMINI_API_KEY` ile)
- **Tehlikeli Aksiyon Onayı:** `system.shutdown`, `system.sleep`, `apps.close` gibi `dangerous=True` aksiyonlarda `confirm` alanı LLM'den gizlenir; Brain kullanıcıdan sesli/yazılı onay almadan çalıştırmaz.
- **Doğal Türkçe TTS:** `edge-tts` (`tr-TR-EmelNeural`) + `miniaudio` / `sounddevice` (hata veya `--no-tts` durumunda konsol fallback)

## Kurulum

```powershell
cd C:\Projelerim\KhaOS\brain
python -m venv .venv
.\.venv\Scripts\python -m pip install -U pip
.\.venv\Scripts\python -m pip install -e ".[voice,cuda,dev]"
```

Yerel LLM için Ollama kurulumu:

```powershell
winget install --id Ollama.Ollama -e --accept-source-agreements --accept-package-agreements
ollama pull qwen2.5:7b
```

## Kullanım

Önce KhaOS Core sunucusunu başlatın (`core\.venv\Scripts\python -m khaos_core`), ardından:

```powershell
# Varsayılan sürekli sesli mod (wake-word + PTT + TTS)
.\.venv\Scripts\python -m khaos_brain

# Yalnızca push-to-talk (wake-word kapalı)
.\.venv\Scripts\python -m khaos_brain --no-wake

# Etkileşimli metin REPL modu
.\.venv\Scripts\python -m khaos_brain --text

# Tek seferlik metin komutu
.\.venv\Scripts\python -m khaos_brain --once "ses seviyesi kaç?"

# Core'dan gelen kodlanmış LLM araç isimlerini listele
.\.venv\Scripts\python -m khaos_brain --list-tools
```

## Gemini Sağlayıcısına Geçiş

`%APPDATA%\KhaOS\brain.json` dosyasında `"provider": "gemini"` ayarlayın (veya `--provider gemini` verin) ve ortam değişkenini tanımlayın:

```powershell
$env:GEMINI_API_KEY = "<api_anahtari>"
.\.venv\Scripts\python -m khaos_brain --provider gemini --text
```

## Özel "Hey KhaOS" Wake-Word Modeli Eğitimi

`openWakeWord` hazır paketinde `"Hey KhaOS"` modeli bulunmadığı için varsayılan olarak `hey_jarvis` kullanılır. Kendi `"Hey KhaOS"` `.onnx` modelinizi eğitmek için:

1. `openWakeWord` resmi Google Colab eğitim defteriyle (*automatic model training*) sentetik pozitif/negatif örnekler üretip `.onnx` dosyasını eğitin.
2. Oluşan `.onnx` dosyasını örneğin `%APPDATA%\KhaOS\models\hey_khaos.onnx` konumuna koyun.
3. `%APPDATA%\KhaOS\brain.json` içinde `"wake_word_model": "C:\\Users\\<kullanici>\\AppData\\Roaming\\KhaOS\\models\\hey_khaos.onnx"` olarak ayarlayın.

## Testler

```powershell
cd C:\Projelerim\KhaOS\brain
.\.venv\Scripts\python -m pytest -q
```
