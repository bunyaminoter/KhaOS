"""Tests for KhaOS Launcher paths, icons, startup registry, and ServiceManager."""

from __future__ import annotations

import sys
import winreg
from pathlib import Path

from khaos_launcher.gui import classify_log_line
from khaos_launcher.icon import create_status_image
from khaos_launcher.manager import ServiceManager
from khaos_launcher.paths import resolve_repo_root, save_launcher_repo_root
from khaos_launcher.startup import disable_startup, enable_startup, is_startup_enabled


class _FakeProc:
    def __init__(self, pid: int = 1234) -> None:
        self.pid = pid
        self.terminated = False
        self.killed = False
        self._code: int | None = None

    def poll(self) -> int | None:
        return self._code

    def terminate(self) -> None:
        self.terminated = True
        self._code = 0

    def wait(self, timeout: float | None = None) -> int:
        self._code = 0
        return 0

    def kill(self) -> None:
        self.killed = True
        self._code = -9


def _make_fake_repo(root: Path) -> Path:
    for comp in ("core", "brain"):
        scripts = root / comp / ".venv" / "Scripts"
        scripts.mkdir(parents=True, exist_ok=True)
        (scripts / "pythonw.exe").write_text("", encoding="utf-8")
    return root


def test_resolve_repo_root_from_env_and_launcher_json(tmp_path: Path, monkeypatch) -> None:
    repo = _make_fake_repo(tmp_path / "repo")
    cfg_dir = tmp_path / "cfg"
    monkeypatch.setenv("KHAOS_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("KHAOS_ROOT", str(repo))
    assert resolve_repo_root() == repo.resolve()

    monkeypatch.delenv("KHAOS_ROOT")
    save_launcher_repo_root(repo)
    assert resolve_repo_root() == repo.resolve()


def test_create_status_image_colors() -> None:
    for state in ("running", "starting", "stopped"):
        img = create_status_image(state, size=64)
        assert img.size == (64, 64)
        assert img.mode == "RGBA"


def test_service_manager_start_and_stop_unloads_ollama(tmp_path: Path, monkeypatch) -> None:
    repo = _make_fake_repo(tmp_path / "repo")
    cfg_dir = tmp_path / "cfg"
    monkeypatch.setenv("KHAOS_CONFIG_DIR", str(cfg_dir))

    spawned: list[list[str]] = []
    procs: list[_FakeProc] = []
    unloaded: list[tuple[str, str]] = []

    def fake_popen(cmd, **kwargs):
        spawned.append(list(cmd))
        proc = _FakeProc(pid=100 + len(procs))
        procs.append(proc)
        return proc

    # Pretend Ollama is already running; Core & Brain are started by manager
    def fake_http_ok(url: str) -> bool:
        if "11434" in url:
            return True
        if "/health" in url:
            return any("khaos_core" in " ".join(c) for c in spawned)
        return False

    def fake_unload(url: str, model: str) -> bool:
        unloaded.append((url, model))
        return True

    states: list[str] = []
    mgr = ServiceManager(
        repo,
        on_state_change=states.append,
        popen_fn=fake_popen,
        http_ok_fn=fake_http_ok,
        unload_fn=fake_unload,
        brain_startup_check_s=0.0,
    )

    assert mgr.start_all() is True
    assert mgr.state == "running"
    assert len(spawned) == 2
    assert "khaos_core" in " ".join(spawned[0])
    assert "khaos_brain" in " ".join(spawned[1])

    mgr.stop_all()
    assert mgr.state == "stopped"
    assert all(p.terminated for p in procs)
    assert unloaded == [("http://127.0.0.1:11434", "qwen2.5:7b")]
    assert states == ["starting", "running", "stopped"]


def test_service_manager_skips_ollama_for_gemini_provider(tmp_path: Path, monkeypatch) -> None:
    import json

    repo = _make_fake_repo(tmp_path / "repo")
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "brain.json").write_text(
        json.dumps({"provider": "gemini", "gemini_model": "gemini-3.5-flash"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("KHAOS_CONFIG_DIR", str(cfg_dir))

    spawned: list[list[str]] = []
    procs: list[_FakeProc] = []
    probed_urls: list[str] = []
    unloaded: list[tuple[str, str]] = []

    def fake_popen(cmd, **kwargs):
        spawned.append(list(cmd))
        proc = _FakeProc(pid=200 + len(procs))
        procs.append(proc)
        return proc

    def fake_http_ok(url: str) -> bool:
        probed_urls.append(url)
        if "11434" in url:
            raise AssertionError("Should not probe Ollama when provider is gemini")
        if "/health" in url:
            return any("khaos_core" in " ".join(c) for c in spawned)
        return False

    def fake_unload(url: str, model: str) -> bool:
        unloaded.append((url, model))
        return True

    mgr = ServiceManager(
        repo,
        popen_fn=fake_popen,
        http_ok_fn=fake_http_ok,
        unload_fn=fake_unload,
        brain_startup_check_s=0.0,
    )

    assert mgr.start_all() is True
    assert mgr.state == "running"
    assert len(spawned) == 2
    assert "khaos_core" in " ".join(spawned[0])
    assert "khaos_brain" in " ".join(spawned[1])
    assert not any("11434" in url for url in probed_urls)

    mgr.stop_all()
    assert mgr.state == "stopped"
    assert all(p.terminated for p in procs)
    assert unloaded == []


def test_service_manager_detects_early_brain_crash(tmp_path: Path, monkeypatch) -> None:
    repo = _make_fake_repo(tmp_path / "repo")
    monkeypatch.setenv("KHAOS_CONFIG_DIR", str(tmp_path / "cfg"))

    class _CrashingBrain(_FakeProc):
        def poll(self) -> int | None:
            return 1

    def fake_popen(cmd, **kwargs):
        if "khaos_brain" in " ".join(cmd):
            return _CrashingBrain()
        return _FakeProc()

    mgr = ServiceManager(
        repo,
        popen_fn=fake_popen,
        http_ok_fn=lambda url: True,
        unload_fn=lambda url, model: True,
        brain_startup_check_s=0.01,
    )
    assert mgr.start_all() is False
    assert mgr.state == "stopped"
    assert mgr.last_error and "KhaOS Brain" in mgr.last_error


def test_service_process_filter_spares_user_apps_and_no_tree_kill(monkeypatch) -> None:
    import subprocess
    from khaos_launcher.manager import _is_service_process, _kill_pid_only

    class _FakePsutilProc:
        def __init__(self, exe: str, cmdline: list[str]) -> None:
            self._exe = exe
            self._cmdline = cmdline

        def name(self) -> str:
            return self._exe

        def cmdline(self) -> list[str]:
            return self._cmdline

    assert _is_service_process(_FakePsutilProc("pythonw.exe", ["pythonw.exe", "-m", "khaos_core"]), "khaos_core") is True
    assert _is_service_process(_FakePsutilProc("pythonw.exe", ["pythonw.exe", "-m", "khaos_brain"]), "khaos_brain") is True
    assert _is_service_process(_FakePsutilProc("ollama.exe", ["ollama.exe", "serve"]), "ollama") is True

    for app_exe, app_cmd in (
        ("chrome.exe", [r"C:\Program Files\Google\Chrome\Application\chrome.exe", "https://youtube.com"]),
        ("msedge.exe", ["msedge.exe", "--profile-directory=Default"]),
        ("opera.exe", ["opera.exe"]),
        ("Spotify.exe", ["Spotify.exe"]),
        ("Code.exe", ["Code.exe"]),
    ):
        assert _is_service_process(_FakePsutilProc(app_exe, app_cmd), "khaos_core") is False
        assert _is_service_process(_FakePsutilProc(app_exe, app_cmd), "khaos_brain") is False

    captured_cmds: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kwargs: captured_cmds.append(list(cmd)))
    _kill_pid_only(9999)
    if sys.platform == "win32":
        assert captured_cmds == [["taskkill", "/PID", "9999", "/F"]]
        assert "/T" not in captured_cmds[0]


def test_startup_registry_isolated_subkey(tmp_path: Path) -> None:
    if sys.platform != "win32":
        return
    test_subkey = r"Software\KhaOS_Test_Startup"
    exe = tmp_path / "KhaOS.exe"
    exe.write_text("", encoding="utf-8")

    try:
        assert is_startup_enabled(value_name="KhaOS_Test", subkey=test_subkey) is False
        enable_startup(exe, args="--minimized", value_name="KhaOS_Test", subkey=test_subkey)
        assert is_startup_enabled(value_name="KhaOS_Test", subkey=test_subkey) is True
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, test_subkey, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, "KhaOS_Test")
            assert val.endswith('--minimized')
        disable_startup(value_name="KhaOS_Test", subkey=test_subkey)
        assert is_startup_enabled(value_name="KhaOS_Test", subkey=test_subkey) is False
    finally:
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, test_subkey)
        except OSError:
            pass


def test_classify_log_line_tags() -> None:
    assert classify_log_line("🎤 Sen: ses seviyesi kaç?") == ("user", False)
    assert classify_log_line("🤖 KhaOS: Ses seviyesi yüzde 50.") == ("assistant", False)
    assert classify_log_line("⚡ Uyandırma algılandı (Efendim?)") == ("wake", False)
    assert classify_log_line(
        "2026-11-28 18:45:55 [INFO] khaos_brain.voice_loop: Wake-word eşleşmedi, duyulan: 'Merhaba'"
    ) == ("heard", True)
    assert classify_log_line("2026-11-28 [INFO] faster_whisper: Processing audio") == ("skip", False)
    assert classify_log_line("2026-11-28 [WARNING] something happened") == ("warn", False)


def test_parse_log_entries_detects_errors_and_voices(tmp_path: Path) -> None:
    from khaos_launcher.telemetry import parse_log_entries

    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "brain.log").write_text(
        "2026-11-29 09:47:41 [INFO] voice: ⚡ Uyandırma algılandı\n"
        "🎤 Sen: WhatsApp'tan mesaj gönder\n"
        "🤖 KhaOS: İşlem başarısız oldu: 'WindowsSystemBackend' object has no attribute 'open_whatsapp_chat'\n",
        encoding="utf-8",
    )
    (logs / "errors.log").write_text(
        "2026-11-29 09:48:01 [ERROR] agent: Confirmed action failed\n",
        encoding="utf-8",
    )

    parsed = parse_log_entries(logs_dir=logs)
    assert parsed["error_count"] == 2
    levels = [e["level"] for e in parsed["entries"]]
    assert "WAKE" in levels
    assert "USER" in levels
    assert "ERROR" in levels


def test_parse_log_entries_collapses_tracebacks_and_honors_clear_marker(tmp_path: Path) -> None:
    from khaos_launcher.telemetry import mark_errors_cleared, parse_log_entries

    logs = tmp_path / "logs"
    logs.mkdir()
    tb_block = (
        "2026-11-30 23:13:16,869 [ERROR] khaos_core.actions.registry: Action 'whatsapp.send_message' failed: Mesaj doğrulanamadı.\n"
        "Traceback (most recent call last):\n"
        '  File "C:\\Projelerim\\KhaOS\\core\\registry.py", line 182, in dispatch\n'
        "    data = await asyncio.to_thread(act.fn, ctx, validated)\n"
        "           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^\n"
        "RuntimeError: Mesaj doğrulanamadı.\n"
    )
    (logs / "errors.log").write_text(tb_block, encoding="utf-8")
    (logs / "core.log").write_text(tb_block, encoding="utf-8")

    before = parse_log_entries(logs_dir=logs)
    assert before["error_count"] == 1

    mark_errors_cleared(logs)
    after_clear = parse_log_entries(logs_dir=logs)
    assert after_clear["error_count"] == 0

    with (logs / "core.log").open("a", encoding="utf-8") as fh:
        fh.write("14:00:00 | ERROR   | khaos_core | Yeni hata oluştu\n")
    after_new = parse_log_entries(logs_dir=logs)
    assert after_new["error_count"] == 1


def test_local_ui_server_auth_snapshot_and_logs(tmp_path: Path, monkeypatch) -> None:
    import json
    import urllib.error
    import urllib.request

    from khaos_launcher.ui_server import LocalUIServer

    repo = _make_fake_repo(tmp_path / "repo")
    cfg_dir = tmp_path / "cfg"
    monkeypatch.setenv("KHAOS_CONFIG_DIR", str(cfg_dir))
    (cfg_dir / "logs").mkdir(parents=True, exist_ok=True)
    (cfg_dir / "logs" / "errors.log").write_text("2026-11-29 [ERROR] test: boom\n", encoding="utf-8")

    mgr = ServiceManager(
        repo,
        http_ok_fn=lambda url: False,
        unload_fn=lambda url, model: True,
        brain_startup_check_s=0.0,
    )
    srv = LocalUIServer(mgr, repo / "KhaOS.exe")
    srv.start()
    try:
        # Unauthenticated API call must return 401
        req_no_tok = urllib.request.Request(f"{srv.index_url}api/logs")
        try:
            urllib.request.urlopen(req_no_tok, timeout=3.0)
            raise AssertionError("Expected 401 HTTPError")
        except urllib.error.HTTPError as exc:
            assert exc.code == 401

        req_ok = urllib.request.Request(
            f"{srv.index_url}api/logs",
            headers={"X-UI-Token": srv.ui_token},
        )
        with urllib.request.urlopen(req_ok, timeout=3.0) as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            assert data["error_count"] == 1

        # Index page injects UI token & separated Home HUD + Control Center views
        with urllib.request.urlopen(srv.index_url, timeout=3.0) as html_resp:
            html = html_resp.read().decode("utf-8")
            assert srv.ui_token in html
            assert "KhaOS Control Center" in html
            assert 'id="view-home"' in html
            assert 'id="view-control"' in html
            assert 'id="hw-subtitle"' not in html
            for tab_id in (
                'id="tab-assistant"',
                'id="tab-memory"',
                'id="tab-ai"',
                'id="tab-voice"',
                'id="tab-integrations"',
                'id="tab-system"',
                'id="tab-devices"',
                'id="tab-logs"',
                'id="set-tts-pitch"',
                'id="set-tts-rate"',
            ):
                assert tab_id in html
    finally:
        srv.stop()


def test_single_instance_lock_blocks_second_acquire() -> None:
    import os

    from khaos_launcher.single_instance import SingleInstanceLock

    suffix = f"Test_{os.getpid()}_{id(object())}"
    lock1 = SingleInstanceLock(name=f"Local\\KhaOS_{suffix}", event_name=f"Local\\KhaOS_Ev_{suffix}")
    lock2 = SingleInstanceLock(name=f"Local\\KhaOS_{suffix}", event_name=f"Local\\KhaOS_Ev_{suffix}")
    try:
        assert lock1.acquire() is True
        assert lock2.acquire() is False
    finally:
        lock2.release()
        lock1.release()

    lock3 = SingleInstanceLock(name=f"Local\\KhaOS_{suffix}", event_name=f"Local\\KhaOS_Ev_{suffix}")
    try:
        assert lock3.acquire() is True
    finally:
        lock3.release()


def test_local_ui_server_brain_settings_memory_and_core_allowlist(tmp_path: Path, monkeypatch) -> None:
    import json
    import urllib.error
    import urllib.request

    from khaos_launcher.ui_server import LocalUIServer

    repo = _make_fake_repo(tmp_path / "repo")
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    secret_key = "fake-test-gemini-secret-value-999"
    groq_secret = "fake-test-groq-secret-value-777"
    (cfg_dir / "brain.json").write_text(
        json.dumps(
            {
                "provider": "gemini",
                "gemini_model": "gemini-3.5-flash",
                "gemini_api_key": secret_key,
                "groq_api_key": groq_secret,
                "memory_enabled": True,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("KHAOS_CONFIG_DIR", str(cfg_dir))

    mgr = ServiceManager(
        repo,
        http_ok_fn=lambda url: False,
        unload_fn=lambda url, model: True,
        brain_startup_check_s=0.0,
    )
    srv = LocalUIServer(mgr, repo / "KhaOS.exe")
    srv.start()
    try:
        headers = {"X-UI-Token": srv.ui_token, "Content-Type": "application/json"}

        # 1) GET /api/brain_settings must never expose gemini_api_key or groq_api_key
        req_get = urllib.request.Request(f"{srv.index_url}api/brain_settings", headers=headers)
        with urllib.request.urlopen(req_get, timeout=3.0) as resp:
            raw_text = resp.read().decode("utf-8")
            assert secret_key not in raw_text
            assert groq_secret not in raw_text
            data = json.loads(raw_text)
            assert data["provider"] == "gemini"
            assert data["gemini_key_configured"] is True
            assert data["gemini_key_length"] == len(secret_key)
            assert data["groq_key_configured"] is True
            assert data["groq_key_length"] == len(groq_secret)
            assert "gemini_api_key" not in data
            assert "groq_api_key" not in data

        # 2) POST /api/brain_settings updates settings while preserving existing keys
        req_post = urllib.request.Request(
            f"{srv.index_url}api/brain_settings",
            data=json.dumps({
                "provider": "groq",
                "groq_model": "llama-3.1-8b-instant",
                "gemini_model": "gemini-3.5-flash-lite",
                "tts_pitch": "-14Hz",
                "tts_rate": "-6%",
                "memory_enabled": False,
            }).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req_post, timeout=3.0) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            assert res["ok"] is True
        saved_brain = json.loads((cfg_dir / "brain.json").read_text(encoding="utf-8"))
        assert saved_brain["provider"] == "groq"
        assert saved_brain["groq_model"] == "llama-3.1-8b-instant"
        assert saved_brain["gemini_model"] == "gemini-3.5-flash-lite"
        assert saved_brain["tts_pitch"] == "-14Hz"
        assert saved_brain["tts_rate"] == "-6%"
        assert saved_brain["memory_enabled"] is False
        assert saved_brain["gemini_api_key"] == secret_key
        assert saved_brain["groq_api_key"] == groq_secret

        # 3) Memory save, FTS search (Turkish), and delete
        req_save_mem = urllib.request.Request(
            f"{srv.index_url}api/memory/save",
            data=json.dumps({"kind": "note", "title": "Toplantı", "content": "Yarın saat 10'da güneş toplantısı var"}).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req_save_mem, timeout=3.0) as resp:
            mem_res = json.loads(resp.read().decode("utf-8"))
            assert mem_res["ok"] is True
            mem_id = mem_res["item"]["id"]

        req_search_mem = urllib.request.Request(
            f"{srv.index_url}api/memory?q=gunes&kind=note",
            headers=headers,
        )
        with urllib.request.urlopen(req_search_mem, timeout=3.0) as resp:
            list_res = json.loads(resp.read().decode("utf-8"))
            assert list_res["total"] == 1
            assert len(list_res["items"]) == 1
            assert list_res["items"][0]["id"] == mem_id

        req_del_mem = urllib.request.Request(
            f"{srv.index_url}api/memory/delete",
            data=json.dumps({"id": mem_id}).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req_del_mem, timeout=3.0) as resp:
            del_res = json.loads(resp.read().decode("utf-8"))
            assert del_res["deleted"] is True

        # 4) Core allowlist rejects dangerous actions like system.shutdown
        req_bad_core = urllib.request.Request(
            f"{srv.index_url}api/action/core",
            data=json.dumps({"action": "system.shutdown", "params": {"delay_s": 0}}).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            urllib.request.urlopen(req_bad_core, timeout=3.0)
            raise AssertionError("Expected 400 HTTPError")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400

        # 5) Voice catalog returns both Female and Male voices, and preview rejects invalid voice IDs
        req_voices = urllib.request.Request(f"{srv.index_url}api/voices", headers=headers)
        with urllib.request.urlopen(req_voices, timeout=3.0) as resp:
            vdata = json.loads(resp.read().decode("utf-8"))
            voices = vdata["voices"]
            assert len(voices) == 10
            ids = {v["id"] for v in voices}
            assert "tr-TR-EmelNeural" in ids
            assert "tr-TR-AhmetNeural" in ids
            assert "en-US-AndrewMultilingualNeural" in ids
            genders = {v["gender"] for v in voices}
            assert genders == {"Female", "Male"}

        req_bad_voice = urllib.request.Request(
            f"{srv.index_url}api/action/preview_voice",
            data=json.dumps({"voice": "bad;voice"}).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            urllib.request.urlopen(req_bad_voice, timeout=3.0)
            raise AssertionError("Expected 400 HTTPError")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
    finally:
        srv.stop()


def test_jarvis_khaos_ico_generation(tmp_path: Path) -> None:
    from PIL import Image

    from khaos_launcher.icon import create_app_logo_image, save_ico

    img = create_app_logo_image(256)
    assert img.size == (256, 256)
    assert img.mode == "RGBA"
    assert img.getbbox() is not None

    ico_path = save_ico(tmp_path / "khaos.ico")
    assert ico_path.is_file()
    assert ico_path.stat().st_size > 1000
    with Image.open(ico_path) as ico:
        assert (256, 256) in (ico.info.get("sizes") or set())


def test_local_ui_server_weather_and_city_update(tmp_path: Path, monkeypatch) -> None:
    import json
    import urllib.request

    from khaos_launcher.ui_server import LocalUIServer
    from khaos_launcher.weather import WeatherService

    repo = _make_fake_repo(tmp_path / "repo")
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    secret_key = "fake-gemini-key-keep-me"
    (cfg_dir / "brain.json").write_text(
        json.dumps({"provider": "groq", "gemini_api_key": secret_key, "weather_city": "İstanbul"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("KHAOS_CONFIG_DIR", str(cfg_dir))

    fetch_calls: list[str] = []

    def fake_fetch(url: str):
        fetch_calls.append(url)
        return {
            "current": {
                "temperature_2m": 8.4,
                "apparent_temperature": 6.2,
                "relative_humidity_2m": 74,
                "wind_speed_10m": 15.0,
                "weather_code": 61,
                "is_day": 1,
            },
            "daily": {
                "time": ["2026-12-05", "2026-12-06", "2026-12-07"],
                "weather_code": [61, 80, 1],
                "temperature_2m_max": [9.0, 8.0, 11.0],
                "temperature_2m_min": [5.0, 4.0, 6.0],
                "precipitation_probability_max": [80, 65, 10],
            },
        }

    mgr = ServiceManager(
        repo,
        http_ok_fn=lambda url: False,
        unload_fn=lambda url, model: True,
        brain_startup_check_s=0.0,
    )
    srv = LocalUIServer(mgr, repo / "KhaOS.exe", weather=WeatherService(fetch_json_fn=fake_fetch))
    srv.start()
    try:
        headers = {"X-UI-Token": srv.ui_token, "Content-Type": "application/json"}
        req_get = urllib.request.Request(f"{srv.index_url}api/weather", headers=headers)
        with urllib.request.urlopen(req_get, timeout=3.0) as resp:
            w = json.loads(resp.read().decode("utf-8"))
            assert w["ok"] is True
            assert w["city"] == "İstanbul"
            assert w["current"]["condition"] == "Yağmurlu"
            assert len(w["daily"]) == 3

        # Cached second call should not hit fake_fetch again
        with urllib.request.urlopen(req_get, timeout=3.0) as resp:
            w2 = json.loads(resp.read().decode("utf-8"))
            assert w2["ok"] is True
        assert len(fetch_calls) == 1

        # Changing city saves weather_city into brain.json without touching secret keys
        req_city = urllib.request.Request(
            f"{srv.index_url}api/weather/city",
            data=json.dumps({"city": "Ankara"}).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req_city, timeout=3.0) as resp:
            cres = json.loads(resp.read().decode("utf-8"))
            assert cres["ok"] is True
            assert cres["city"] == "Ankara"
            assert cres["weather"]["city"] == "Ankara"

        saved = json.loads((cfg_dir / "brain.json").read_text(encoding="utf-8"))
        assert saved["weather_city"] == "Ankara"
        assert saved["gemini_api_key"] == secret_key
    finally:
        srv.stop()
