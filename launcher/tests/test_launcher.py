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

        # Index page injects UI token
        with urllib.request.urlopen(srv.index_url, timeout=3.0) as html_resp:
            html = html_resp.read().decode("utf-8")
            assert srv.ui_token in html
            assert "KhaOS Control Center" in html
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
