# KhaOS Launcher

**KhaOS Launcher**, Windows sistem tepsisinden **Ollama**, **KhaOS Core** ve **KhaOS Brain** süreçlerini tek tıkla yöneten hafif masaüstü başlatıcısıdır.

## Özellikler

- **Masaüstü `KhaOS.exe`:** Konsol penceresi açmadan arka planda çalışır; tek örnek (`SingleInstanceLock`) kilidi vardır.
- **Otomatik Başlangıç:** Windows açılışında (`HKCU\Software\Microsoft\Windows\CurrentVersion\Run\KhaOS`) otomatik başlar; tepsi menüsünden açılıp kapatılabilir.
- **Oyun Modu / GPU Boşaltma:** Sağ tık → **Oyun Modu / Durdur (GPU Boşalt)** seçildiğinde `khaos_brain` (`faster-whisper`), `khaos_core` ve Ollama VRAM'deki model (`keep_alive: 0`) anında kapatılarak RTX GPU tamamen boşaltılır.
- **Tek Tıkla Yeniden Başlatma:** Oyun sonrası **KhaOS'u Başlat** ile tüm servisler yeniden ayağa kalkar.

## Kurulum ve Derleme

```powershell
cd C:\Projelerim\KhaOS\launcher
python -m venv .venv
.\.venv\Scripts\python -m pip install -U pip
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python scripts\build_exe.py
```

Derleme çıktısı `launcher/dist/KhaOS.exe` olarak üretilir, masaüstüne (`Desktop\KhaOS.exe`) kopyalanır, `%APPDATA%\KhaOS\launcher.json` dosyasına repo kök dizini kaydedilir ve Windows başlangıç kaydı etkinleştirilir.
