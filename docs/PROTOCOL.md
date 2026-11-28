# KhaOS İletişim Protokolü Spesifikasyonu (v0.1.0)

Bu doküman **KhaOS Core** ile istemciler (CLI, KhaOS Pulse, KhaOS Brain) arasındaki WebSocket, UDP ve REST sözleşmelerini tanımlar.

---

## 1. WebSocket Protokolü (`ws://<host>:8765/ws`)

Tüm mesajlar UTF-8 JSON nesneleridir ve `type` alanı içerir.

### 1.1. El Sıkışma (Handshake) — Zorunlu İlk Mesaj

İstemci bağlandıktan sonra göndereceği **ilk mesaj** `hello` olmalıdır.

**İstek (`client → server`):**
```json
{
  "type": "hello",
  "token": "<config_token>",
  "client": "cli",
  "version": "0.1.0"
}
```
- `client` örn.: `"cli"`, `"pulse-android"`, `"brain"`. (Faz 2 **KhaOS Brain** istemcisi `client: "brain"` ile bağlanıp `list_actions` ve `action`/`result` akışını doğrudan kullanır.)

**Başarılı Yanıt (`server → client`):**
```json
{
  "type": "welcome",
  "session": "a1b2c3d4e5f60718",
  "udp_port": 8766,
  "server_version": "0.1.0"
}
```
- `session`: 8 baytlık rastgele oturum kimliğinin 16 karakterlik lowercase hex karşılığıdır. UDP paket başlığında `bytes.fromhex(session)` olarak kullanılır. WebSocket bağlantısı kapandığında oturum `SessionStore`'dan silinir.

**Hatalı Token (`server → client`):**
```json
{
  "type": "error",
  "code": "auth_failed",
  "message": "Invalid authentication token"
}
```
Ardından sunucu bağlantıyı WebSocket close code **`4401`** ile kapatır.

**`hello` Öncesi Başka Mesaj Gönderilirse:**
```json
{
  "type": "error",
  "code": "not_authenticated",
  "message": "First message must be 'hello'"
}
```
Ardından sunucu bağlantıyı close code **`4401`** ile kapatır.

### 1.2. Aksiyon Çalıştırma (`action` → `result`)

**İstek (`client → server`):**
```json
{
  "type": "action",
  "id": "req-1",
  "name": "volume.set",
  "params": {
    "level": 40
  }
}
```

**Başarılı Yanıt (`server → client`):**
```json
{
  "type": "result",
  "id": "req-1",
  "ok": true,
  "data": {
    "level": 40,
    "muted": false
  }
}
```

**Hatalı Yanıt (`server → client`):**
```json
{
  "type": "result",
  "id": "req-1",
  "ok": false,
  "error": {
    "code": "confirmation_required",
    "message": "Action 'system.shutdown' requires confirm=true"
  }
}
```

**Standart Hata Kodları:**
| Kod | Anlamı |
| :--- | :--- |
| `unknown_action` | Kayıtlı olmayan aksiyon adı |
| `invalid_params` | Pydantic doğrulama hatası veya geçersiz parametre |
| `confirmation_required` | `dangerous=true` aksiyon için `confirm=true` verilmedi |
| `action_failed` | İşletim sistemi veya backend çalıştırma hatası |
| `not_authenticated` | `hello` el sıkışması yapılmadan mesaj gönderildi |
| `auth_failed` | Token geçersiz |
| `bad_message` | Geçersiz JSON veya bilinmeyen mesaj formatı |

### 1.3. Aksiyon Şemalarını Listeleme (`list_actions` → `actions`)

**İstek:**
```json
{
  "type": "list_actions"
}
```

**Yanıt:**
```json
{
  "type": "actions",
  "actions": [
    {
      "name": "volume.set",
      "description": "Set master system volume level (0-100).",
      "dangerous": false,
      "params_schema": {
        "properties": {
          "level": { "maximum": 100, "minimum": 0, "type": "integer" }
        },
        "required": ["level"],
        "type": "object"
      }
    }
  ]
}
```

### 1.4. Bağlantı Canlılık Kontrolü (`ping` → `pong`)

- İstek: `{"type": "ping"}`
- Yanıt: `{"type": "pong"}`

---

## 2. UDP İkili Protokolü (Port `8766`)

Düşük gecikmeli fare ve kaydırma akışı için tasarlanmıştır. Tüm çok baytlı sayılar **little-endian (`<`)** kodlanır.

### 2.1. Sabit Başlık (14 Bayt — `struct "<2sBB8sH"`)

| Alan | Boyut | Tip | Değer / Açıklama |
| :--- | :--- | :--- | :--- |
| `magic` | 2 bayt | `2s` | Sabit `b"KH"` |
| `version` | 1 bayt | `B` | Protokol sürümü: `1` |
| `type` | 1 bayt | `B` | Paket tipi (`0x01`, `0x02`, `0x03`) |
| `session` | 8 bayt | `8s` | `welcome.session` hex değerinin ham 8 baytı |
| `seq` | 2 bayt | `H` | Sıra numarası (`0..65535`, wrap-around destekli) |

### 2.2. Gövde Tipleri (Payload)

#### `0x01` — `MOVE` (4 Bayt — `struct "<hh"`)
- `dx` (`int16`): Yatay bağıl piksel hareketi
- `dy` (`int16`): Dikey bağıl piksel hareketi

#### `0x02` — `SCROLL` (4 Bayt — `struct "<hh"`)
- `dx` (`int16`): Yatay kaydırma miktarı
- `dy` (`int16`): Dikey kaydırma miktarı

#### `0x03` — `BUTTON` (2 Bayt — `struct "<BB"`)
- `button` (`uint8`): `0` = sol (`left`), `1` = sağ (`right`), `2` = orta (`middle`)
- `state` (`uint8`): `0` = `up`, `1` = `down`, `2` = `click`, `3` = `double`

### 2.3. Paket Doğrulama ve Sıra Numarası (Sequence) Kuralları
1. Başlık boyutundan küçük, `magic != b"KH"`, `version != 1`, bilinmeyen `type`, eksik gövde uzunluğu veya `SessionStore`'da bulunmayan `session` içeren paketler yanıt üretmeden sessizce düşürülür (debug log yazılır).
2. **Eskimiş `MOVE` paketleri:** Oturum bazında son işlenen `seq` takip edilir. 16-bit modüler fark `(seq - last_seq) & 0xFFFF` değeri `0` veya `>= 0x8000` ise (yani paket eski veya yinelenen ise) **`MOVE` (`0x01`)** paketleri düşürülür. `BUTTON` paketleri sıra dışı gelse bile tıklama kaybını önlemek için işlenir.

---

## 3. REST API (`http://<host>:8765`)

| Method & Path | Auth | Açıklama |
| :--- | :--- | :--- |
| `GET /health` | Yok | `{"status": "ok", "version": "0.1.0"}` döner |
| `GET /actions` | `X-KhaOS-Token` | Kayıtlı aksiyon şemalarını döner (`{"actions": [...]}`) |
| `POST /actions/{name}` | `X-KhaOS-Token` | JSON gövdesindeki parametrelerle aksiyonu çalıştırır (`{"ok": true, "data": ...}`) |

- `X-KhaOS-Token` başlığı eksik veya hatalıysa HTTP **`401 Unauthorized`** döner.
- Aksiyon `ok=false` dönerse hata koduna göre uygun HTTP durum kodu (`404` unknown_action, `422` invalid_params, `400` confirmation_required, `500` action_failed) ile `ActionResult` JSON'ı döner.

---

## 4. KhaOS Brain HTTP Köprüsü (`http://<host>:8767`)

KhaOS Pulse mobil uygulamasının sesli/yazılı doğal dil komutlarını KhaOS Brain'e iletmesi için `aiohttp` tabanlı hafif köprü:

| Method & Path | Auth | Açıklama |
| :--- | :--- | :--- |
| `GET /health` | Yok | `{"status": "ok", "version": "0.1.0"}` döner |
| `POST /ask` | `X-KhaOS-Token` | `{"text": "..."}` gövdesini `Agent.handle()` ile işler ve `{"ok": true, "reply": "..."}` döner |

- Token değeri KhaOS Core `config.json` token'ı ile aynıdır (`secrets.compare_digest`). Eksik veya hatalıysa **`401 Unauthorized`** döner.
