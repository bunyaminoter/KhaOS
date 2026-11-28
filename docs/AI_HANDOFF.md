# KhaOS — AI Devir Notu (Handoff)

Bu dosya, sohbet uzadığında veya model değiştiğinde (ör. Claude Opus → Gemini 4 Neon) yeni modelin projeyi sıfır kayıpla devralması için tutulur.

## 1. Önce Okunacak Dosyalar
1. [README.md](../README.md) — Genel vizyon ve modül haritası.
2. [ARCHITECTURE.md](ARCHITECTURE.md) — Katmanlar, COM thread kuralı, güvenlik sınırları.
3. [PROTOCOL.md](PROTOCOL.md) — WebSocket, UDP ikili paket formatı (`KH`), REST uç noktaları.
4. [PROGRESS.md](PROGRESS.md) — Tamamlananlar, test sayıları ve bilinen eksikler.

## 2. Ortam Bilgisi
- **İşletim Sistemi:** Windows 11 Pro
- **Python:** 3.11.0 (`python` komutu; `py` launcher mevcut değil)
- **GPU:** NVIDIA GeForce RTX 5050 Laptop GPU (8 GB VRAM — Faz 2 `faster-whisper` için ideal)
- **Flutter:** 3.41.4 (Faz 3 için)

## 3. Çalıştırma ve Test Komutları
```powershell
# KhaOS Core
cd C:\Projelerim\KhaOS\core
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m khaos_core

# KhaOS Brain
cd C:\Projelerim\KhaOS\brain
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m khaos_brain --text

# KhaOS Launcher (System Tray & Build)
cd C:\Projelerim\KhaOS\launcher
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python scripts\build_exe.py
```

## 4. Dikkat Edilecek Kritik Kurallar
- `backends/` klasörü adı değiştirilmemeli (stdlib `platform` çakışmasını önlemek için seçildi).
- `PycawAudioBackend` yalnızca tek işçili COM thread havuzunda çalışmalıdır (`comtypes.CoInitialize`).
- `apps.open` / `apps.close` yalnızca `config.json` içindeki `app_aliases` listesine izin verir; `shell=True` yasaktır.
- `dangerous=True` aksiyonlar `confirm=True` olmadan çalıştırılmaz.
- Unit testler daima `fake` backend'lerle koşmalıdır; gerçek ses/fare/güç API'lerini tetiklemeyin.

## 5. Sıradaki İş
1. Kullanıcının kendi etkileşimli masaüstü PowerShell'inde `mouse.move dx=50 dy=0` duman testini doğrulaması (ajan sandbox'ında Win32 Error 5 nedeniyle bloklanıyor).
2. Kullanıcının masaüstündeki `KhaOS.exe` sistem tepsisi uygulamasını açıp sürekli `"Hey KhaOS"` dinlemesini ve Oyun Modu (GPU boşaltma) akışını doğrulaması.
3. **Faz 3 — KhaOS Pulse:** `pulse/` altında Flutter Android istemcisi (düşük gecikmeli UDP Touchpad + Air-Mouse, Android `MediaSession` ile Huawei Watch Fit 2 medya kontrol köprüsü).
