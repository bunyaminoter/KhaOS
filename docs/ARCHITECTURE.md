# KhaOS Mimari Tasarım Dokümanı

## 1. Genel Bakış

**KhaOS** (*Kinetic Human-AI Orchestration System*), bilgisayar kontrolünü üç ana kanalla birleştiren katmanlı bir yerel otomasyon sistemidir:

1. **KhaOS Core (`core/`):** Windows işletim sistemi kaynaklarını (ses, medya, fare, klavye, uygulamalar, güç/parlaklık) güvenli, şemalı aksiyonlar halinde dışarı açan sunucu çekirdeği.
2. **KhaOS Brain (Faz 2):** Wake-word (*"Hey KhaOS"*), Faster-Whisper (CUDA) ile Türkçe ses tanıma, LLM Tool-Calling ve Edge-TTS ile sesli yanıt katmanı.
3. **KhaOS Pulse (Faz 3):** Android Flutter uygulaması; UDP üzerinden touchpad/air-mouse ve Android `MediaSession` aracılığıyla Huawei Watch Fit 2 medya köprüsü.

## 2. Bileşen Diyagramı

```mermaid
flowchart LR
    subgraph Clients["İstemci Katmanı"]
        CLI["CLI / Test İstemcisi"]
        Pulse["KhaOS Pulse (Flutter Android)"]
        Watch["Huawei Watch Fit 2 (MediaSession Köprüsü)"]
        Brain["KhaOS Brain (Faz 2: STT + LLM)"]
        Watch -->|"Bluetooth Media Control"| Pulse
    end

    subgraph Transport["İletişim Katmanı (KhaOS Core Server)"]
        WS["FastAPI WebSocket (/ws)"]
        REST["FastAPI REST (/health, /actions)"]
        UDP["AsyncIO UDP Endpoint (:8766)"]
        Sess["SessionStore (Token -> 8B Session ID)"]
        WS --> Sess
        UDP --> Sess
    end

    subgraph Engine["Aksiyon Motoru"]
        Reg["ActionRegistry (Pydantic Şema + Dispatch)"]
        Ctx["ActionContext"]
        Reg --> Ctx
    end

    subgraph Backends["İşletim Sistemi Soyutlama Katmanı (backends/)"]
        Inp["InputBackend (pynput)"]
        Aud["AudioBackend (pycaw + Tek Thread COM)"]
        Med["MediaBackend (pynput Media Keys + WinRT)"]
        Sys["SystemBackend (psutil + Win32 + sbc)"]
        Fake["Fake Backends (Unit Testler)"]
    end

    CLI <-->|"JSON"| WS
    Pulse <-->|"JSON (Komut/Durum)"| WS
    Pulse -->|"Binary KH Packets (Mouse)"| UDP
    Brain -->|"Tool Call Dispatch"| Reg
    WS --> Reg
    REST --> Reg
    UDP --> Inp
    Ctx --> Inp & Aud & Med & Sys
```

## 3. Çekirdek Tasarım Kararları ve Teknik Tuzaklar

### 3.1. Tek Kaynak Şema: `ActionRegistry` (LLM Tool-Calling Hazırlığı)
- Tüm yetenekler `alan.fiil` formatında isimlendirilir (`volume.set`, `media.next`, `system.stats`).
- Her aksiyon kendi `pydantic.BaseModel` parametre sınıfına sahiptir. `ActionRegistry.list_schemas()` doğrudan `model_json_schema()` üretir.
- **Neden önemli?** Faz 2'de eklenecek LLM (Ollama/Gemini/OpenAI), hiçbir ek yapıştırıcı kod yazılmadan doğrudan bu şema listesini "tool definitions" olarak alıp `registry.dispatch()` çağırabilecektir.
- `dangerous=True` işaretli aksiyonlar (`apps.close`, `system.sleep`, `system.shutdown`) parametrelerde açıkça `confirm=True` gelmeden `confirmation_required` hatası döner.
- Senkron OS çağrıları event loop'u bloklamamak için `asyncio.to_thread()` ile çalıştırılır.

### 3.2. `backends/` Soyutlama Katmanı ve Test İzolasyonu
- Paket alt modülü stdlib `platform` modülüyle çakışmaması için **`backends/`** olarak adlandırılmıştır.
- Aksiyon fonksiyonları doğrudan Windows/pynput/pycaw çağrısı yapmaz; `ActionContext` içindeki arayüzleri (`InputBackend`, `AudioBackend`, `MediaBackend`, `SystemBackend`) kullanır.
- Tüm otomatik testler `Fake*Backend` sınıflarıyla çalışır; test koşumu sırasında gerçek bilgisayarın sesi değişmez, mouse hareket etmez veya sistem kilitlenmez.

### 3.3. `pycaw` ve Windows COM Thread Güvenliği
- Windows Core Audio API (`pycaw` / `comtypes`), çağrı yapılan her iş parçacığında `comtypes.CoInitialize()` başlatılmasını gerektirir. FastAPI/asyncio farklı worker thread'ler kullanabildiği için rastgele thread'lerden pycaw çağırmak COM hatalarına yol açar.
- **Çözüm:** `PycawAudioBackend`, `initializer=comtypes.CoInitialize` ile başlatılan **tek işçili (`max_workers=1`) özel bir `ThreadPoolExecutor`** kullanır. Tüm ses okuma/yazma işlemleri bu tek COM thread'i üzerinden yürütülür.
- Ayrıca `pycaw` sürümleri arasındaki API farkını (`AudioUtilities.GetSpeakers().EndpointVolume` vs. `devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)`) yönetmek için iki yol da desteklenir.

### 3.4. Opsiyonel `winrt` Medya Bilgisi (`now_playing`)
- Windows `GlobalSystemMediaTransportControlsSessionManager` (WinRT) paketi bazı Python/ortam kombinasyonlarında derleme veya kurulum sorunu çıkarabilir.
- Bu nedenle `winrt-*` paketleri `pyproject.toml` içinde opsiyonel `[media]` extra'sına alınmıştır. Paket yoksa `media.now_playing` hata fırlatmak yerine zarifçe `{"available": false}` döner; temel medya kontrol tuşları (`play_pause`, `next`, `previous`, `stop`) `pynput` üzerinden çalışmaya devam eder.

### 3.5. Güvenlik, Host Seçimi ve İletişim
- **Varsayılan Host (`127.0.0.1`):** Faz 1'de güvenlik ve Windows Firewall uyarılarını tetiklememek için sunucu yalnızca loopback (`127.0.0.1`) dinler. Faz 3'te telefon bağlanacağında `0.0.0.0` ve Windows Güvenlik Duvarı kuralı eklenecektir.
- **Token Doğrulama:** İlk çalıştırmada `%APPDATA%\KhaOS\config.json` içinde `secrets.token_urlsafe(24)` ile kalıcı token üretilir (testler için `KHAOS_CONFIG_DIR` ile geçersiz kılınabilir). Token karşılaştırmaları zamanlama saldırılarına karşı `secrets.compare_digest` ile yapılır. Konsolda token maskelenir (`--show-token` ile açık basılır).
- **Uygulama Güvenliği (`apps.open` / `apps.close`):** Keyfi kabuk komutu (`shell=True`) kesinlikle yasaktır. Yalnızca `config.json` içindeki `app_aliases` sözlüğünde tanımlı uygulamalar `shutil.which` + `subprocess.Popen(shell=False)` veya URI için `os.startfile` ile başlatılabilir.
- **Hibrit Ağ Mimarisi:** Güvenilirlik gerektiren komutlar WebSocket (TCP) üzerinden JSON ile, 60–120 Hz akıcılık gerektiren mouse hareketleri ise oturum doğrulamalı ikili (binary) UDP paketleriyle taşınır.

### 3.6. Bağıl Fare Hareketi (`SendInput`) ve UIPI Sınırı
- `pynput` kütüphanesinin `Controller.move(dx, dy)` metodu mevcut imleç konumunu `GetCursorPos` ile okuyup mutlak koordinat yazar; bu hem touchpad akışı için yanlıştır hem de `GetCursorPos` başarısız olduğunda (`None`) çöker. Bu nedenle `PynputInputBackend.move()` doğrudan Win32 `SendInput` (`MOUSEEVENTF_MOVE`) ile gerçek bağıl fare hareketi gönderir ve erişim reddedilirse (Error 5 / UIPI) açıklayıcı `RuntimeError` fırlatır.

### 3.7. KhaOS Brain Mimarisi (Faz 2)
- **Ayrı Paket & WebSocket İstemcisi:** `brain/` (`khaos-brain`), ağır ses/CUDA bağımlılıklarını `core/`'dan izole tutmak için ayrı bir Python paketi olarak tasarlanmıştır. Core sunucusuna WebSocket (`client="brain"`) üzerinden bağlanır, `list_actions` ile şemaları çeker ve `action`/`result` mesajlarıyla dispatch eder.
- **Tool İsim Kodlama ve Şema Temizliği:** LLM sağlayıcılarının nokta kısıtı nedeniyle aksiyon adları `volume.set` ↔ `volume__set` biçiminde kodlanır. `confirm` alanı LLM şemasından her zaman silinir. Gemini için `sanitize_schema()` Pydantic metadata alanlarını temizler, `anyOf: [{type: X}, {type: "null"}]` yapılarını `nullable: true` biçimine çevirir ve boş `properties` içeren nesnelerde `parameters` alanını göndermez.
- **Sağlayıcı Soyutlaması ve Gemini `thoughtSignature`:** `OllamaProvider` (varsayılan `qwen2.5:7b`) ve `GeminiProvider` (`gemini-2.5-flash`) doğrudan `httpx` kullanır. Gemini 2.5 modellerinin çok turlu tool-calling'de hata vermemesi için modelin döndürdüğü `candidates[0].content` (içindeki `thoughtSignature` dâhil) konuşma geçmişine değiştirilmeden eklenir.
- **Tehlikeli Aksiyon Onay Akışı:** `dangerous=True` aksiyonlarda LLM'in gönderdiği olası `confirm` değeri Brain tarafından silinir; aksiyon çalıştırılmadan `PendingConfirmation` kaydedilir ve kullanıcıya Türkçe onay sorusu sorulur. Bir sonraki yanıtta Türkçe-duyarlı küçük harf dönüşümüyle (`İ→i`, `I→ı`) onay sözcüğü algılanırsa `confirm=True` ile çalıştırılır, aksi halde iptal edilir; onay turu LLM'e gitmez.
- **Windows CUDA DLL Yolu (`cuda_setup.py`):** `faster_whisper` import edilmeden önce `site-packages/nvidia/*/bin` dizinleri `os.add_dll_directory()` ve `PATH` başına eklenir; CUDA başlatılamazsa otomatik olarak `cpu` (`small`, `int8`) moduna düşülür.
- **"Hey KhaOS" Whisper Wake-Word (`voice_loop.py`):** Varsayılan `wake_mode="whisper"` modunda mikrofon frame'leri enerji eşiğiyle izlenir; sessizlikte Whisper/GPU çalıştırılmaz. Konuşma tespit edildiğinde kısa segment `WhisperSTT` ile çözülür ve `match_wake_phrase()` `"hey khaos"` / fonetik varyantlarını kontrol eder (aynı cümlede komut varsa doğrudan çalıştırır, yoksa bip sonrası komutu dinler; aktif onay penceresinde wake-word aranmaz).

### 3.8. KhaOS Launcher (System Tray & Oyun Modu)
- **`launcher/` (`khaos-launcher` / `KhaOS.exe`):** `pystray` + `Pillow` ile Windows sistem tepsisinden Ollama, `khaos_core` ve `khaos_brain` alt süreçlerini (`pythonw.exe`, `CREATE_NO_WINDOW`) yönetir.
- **Tek Örnek & Başlangıç:** Win32 `CreateMutexW` tek örnek kilidi (`Local\KhaOSLauncherMutex`) ve `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\KhaOS` otomatik başlangıç kaydı içerir.
- **Oyun Modu (GPU VRAM Boşaltma):** Durdur / Oyun Modu seçildiğinde Brain (`faster-whisper`) ve Core süreçleri kapatılır, Ollama'ya `keep_alive: 0` gönderilerek `qwen2.5:7b` VRAM'den anında atılır ve Launcher'ın başlattığı Ollama servisi sonlandırılır.

### 3.9. KhaOS Pulse & Brain HTTP Köprüsü (Faz 3)
- **Mobil İletişim (`pulse/`):** Flutter Android uygulaması `dart:io` `WebSocket` (`client="pulse-android"`) üzerinden şemalı aksiyonları, `RawDatagramSocket` üzerinden `KH` ikili UDP hareket/kaydırma/tıklama paketlerini doğrudan Core'a gönderir.
- **Brain HTTP Köprüsü (`http_bridge.py`):** Brain sesli modda çalışırken `0.0.0.0:8767` üzerinde token korumalı (`X-KhaOS-Token`) `POST /ask` ve `GET /health` uç noktalarını açar; telefondan konuşma tanıma (`RecognizerIntent` `tr-TR`) veya metinle gelen komutlar `asyncio.Lock` altında `Agent.handle()` üzerinden çalıştırılır.
- **Huawei Watch Fit 2 Köprüsü (`PulseMediaService.kt`):** Android tarafında `FOREGROUND_SERVICE_MEDIA_PLAYBACK` ön plan servisiyle aktif bir `MediaSession` ve `VolumeProvider` yayınlar; PC'deki parça bilgisi saate iletilirken saatin oynat/duraklat, ileri/geri ve ses +/- komutları `MethodChannel("com.khaos.pulse/bridge")` aracılığıyla PC'ye aktarılır.
