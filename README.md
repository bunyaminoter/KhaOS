# KhaOS — Kinetic Human-AI Orchestration System

**KhaOS**, bilgisayarı sesli komutlar, yapay zekâ ajanları (LLM tool-calling), akıllı telefon dokunmatik yüzeyi (touchpad / air-mouse) ve akıllı saat (Huawei Watch Fit 2 medya köprüsü) üzerinden uçtan uca kontrol etmek için tasarlanmış modüler bir otomasyon ekosistemidir.

## Modüller

| Modül | Konum | Teknoloji | Durum |
| :--- | :--- | :--- | :--- |
| **KhaOS Core** | [`core/`](core/) | Python 3.11, FastAPI, WebSockets, UDP, pynput, pycaw | Faz 1 (Aktif) |
| **KhaOS Brain** | [`brain/`](brain/) | Python 3.11, "Hey KhaOS" Whisper Wake-Word, Faster-Whisper (CUDA), Ollama / Gemini, Edge-TTS | Faz 2 (Aktif) |
| **KhaOS Launcher** | [`launcher/`](launcher/) | Python 3.11, pystray, Pillow, PyInstaller (`KhaOS.exe`), GPU Oyun Modu | Faz 2 (Aktif) |
| **KhaOS Pulse** | [`pulse/`](pulse/) | Flutter (Android), UDP/WS, Gyroscope, MediaSession Bridge | Faz 3 (Aktif) |
| **KhaOS Link** | `core/` + `launcher/` + `pulse/` | QR eşleştirme, şifreli yerel iletişim | Faz 4 (Planlandı) |

## Hızlı Başlangıç (KhaOS Core)

```powershell
cd C:\Projelerim\KhaOS\core
python -m venv .venv
.\.venv\Scripts\python -m pip install -U pip
.\.venv\Scripts\pip install -e ".[dev,media]"
.\.venv\Scripts\python -m khaos_core
```

Varsayılan sunucu adresleri:
- **REST & WebSocket:** `http://127.0.0.1:8765` (`ws://127.0.0.1:8765/ws`)
- **UDP Düşük Gecikmeli Akış:** `127.0.0.1:8766`

CLI istemcisi ile test:

```powershell
.\.venv\Scripts\python scripts\cli_client.py --list
.\.venv\Scripts\python scripts\cli_client.py volume.get
.\.venv\Scripts\python scripts\cli_client.py system.stats
```

## Dokümantasyon

- [Mimari Tasarım](docs/ARCHITECTURE.md)
- [İletişim Protokolü (WS / UDP / REST)](docs/PROTOCOL.md)
- [İlerleme Takibi](docs/PROGRESS.md)
- [AI Devir Notu](docs/AI_HANDOFF.md)
