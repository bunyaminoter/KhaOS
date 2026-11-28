# KhaOS Core

KhaOS ekosisteminin Windows üzerinde çalışan PC otomasyon çekirdeği ve ağ sunucusudur.

## Kurulum

```powershell
cd C:\Projelerim\KhaOS\core
python -m venv .venv
.\.venv\Scripts\python -m pip install -U pip
.\.venv\Scripts\pip install -e ".[dev,media]"
```

*(Eğer `winrt-*` paketleri ortamınızda derlenemezse `pip install -e ".[dev]"` ile devam edebilirsiniz; `media.now_playing` aksiyonu zarifçe `{"available": false}` döner.)*

## Çalıştırma

```powershell
.\.venv\Scripts\python -m khaos_core
# Token'ı tam görmek için:
.\.venv\Scripts\python -m khaos_core --show-token
```

## CLI İstemcisi ile Test

```powershell
.\.venv\Scripts\python scripts\cli_client.py --list
.\.venv\Scripts\python scripts\cli_client.py volume.get
.\.venv\Scripts\python scripts\cli_client.py system.stats
.\.venv\Scripts\python scripts\cli_client.py mouse.move dx=10 dy=0
```

## Testler

```powershell
.\.venv\Scripts\python -m pytest -q
```
