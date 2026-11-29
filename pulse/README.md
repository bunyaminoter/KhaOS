# KhaOS Pulse

**KhaOS Pulse**, Android telefon ve **Huawei Watch Fit 2** üzerinden KhaOS Core ve KhaOS Brain'i yerel ağda kontrol eden Flutter uygulamasıdır.

## Özellikler

- **Touchpad & Air-Mouse (UDP `KH`):**
  - 1 parmak sürükleme (fare imleci), kısa dokunuş (sol tık), çift dokunuş (çift tık), 2 parmak hareket (kaydırma), 2 parmak dokunuş (sağ tık) ve Sürükle Kilidi.
  - Jiroskop (`sensors_plus`) tabanlı **Air-Mouse** (aç/kapa anahtarı ve basılı tut modu).
  - Hızlı klavye metin yazma (`keyboard.type_text`) ve Enter tuşu.
- **Medya & Huawei Watch Fit 2 Köprüsü (`PulseMediaService`):**
  - Ön plan servisi (`FOREGROUND_SERVICE_MEDIA_PLAYBACK`) ile Android `MediaSession` ve `VolumeProvider` yayınlar.
  - PC'deki o an çalan şarkı/sanatçı bilgisi saate yansır; saatteki oynat/duraklat, ileri/geri ve ses +/- tuşları WebSocket üzerinden doğrudan PC'yi yönetir.
- **Uzaktan Bas-Konuş & Metin Asistanı:**
  - Android konuşma tanıma (`RecognizerIntent`, `tr-TR`) veya metin girişi ile KhaOS Brain HTTP köprüsüne (`POST /ask`, port `8767`) komut gönderir; tehlikeli aksiyonlarda tek dokunuş onay/ret butonları sunar.
  - **Saat Mikrofonu / Ses Politikası (Kalıcı):** Saat hoparlöründen sesli yanıt (TTS / VoIP ses çıkışı) kullanıcı kararıyla kalıcı olarak kaldırılmıştır ve **bir daha eklenmeyecektir**; saat üzerinden yalnızca medya kontrolleri ve saat mikrofonuyla sesli komut gönderimi desteklenir.
- **Sistem & Bağlantı Paneli:**
  - Canlı CPU, RAM, pil durumu, izinli uygulamaları (`apps.open`) tek dokunuşla açma ve onaylı güç kontrolleri (Kilitle / Uyku / Kapat / İptal).


## Geliştirme ve Kurulum

```powershell
cd C:\Projelerim\KhaOS\pulse
flutter pub get
flutter test
flutter analyze
flutter build apk --debug
adb install -r build\app\outputs\flutter-apk\app-debug.apk
```
