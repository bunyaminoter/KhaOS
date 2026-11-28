# KhaOS Pulse (Faz 3 — Planlandı)

**KhaOS Pulse**, akıllı telefon (Android) ve **Huawei Watch Fit 2** üzerinden KhaOS Core'u uzaktan yönetmek için geliştirilecek Flutter uygulamasıdır.

> Not: Bu klasör Faz 3'te `flutter create` ile oluşturulacaktır. Faz 1 kapsamında sadece planlama notu olarak yer alır.

## Planlanan Özellikler

1. **Düşük Gecikmeli Touchpad & Air-Mouse:**
   - Parmak hareketlerini UDP (`KH` ikili protokolü, port `8766`) üzerinden PC'ye 60–120 Hz hızında aktarır.
   - Tek dokunuş sol tık, çift parmak sağ tık, iki parmak kaydırma ve jiroskop tabanlı Air-Mouse modu.
2. **Uzaktan Bas-Konuş (Push-to-Talk) Mikrofon:**
   - Ses akışını veya metne çevrilmiş komutu WebSocket üzerinden KhaOS Brain/Core'a gönderir.
3. **Huawei Watch Fit 2 MediaSession Köprüsü:**
   - Android tarafında saatin medya kontrol ekranının bağlanabileceği bir `MediaSession` oluşturarak saatin ileri/geri/duraklat tuşlarını PC medya veya özel aksiyonlara yönlendirir.
4. **Canlı Durum Paneli:**
   - PC'deki o an çalan şarkı, ses seviyesi ve sistem istatistiklerini (CPU/RAM/Batarya) gösterir.
