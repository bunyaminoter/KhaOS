"""Process and GPU lifecycle manager for Ollama, KhaOS Core, and KhaOS Brain."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import psutil

from khaos_launcher.paths import (
    find_ollama_exe,
    get_logs_dir,
    get_venv_python,
    read_brain_llm_config,
    read_core_health_url,
)

logger = logging.getLogger(__name__)

ServiceState = Literal["stopped", "starting", "running"]

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _http_get_ok(url: str, timeout_s: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def unload_ollama_model(ollama_url: str, model: str, *, timeout_s: float = 5.0) -> bool:
    """Ask Ollama to evict the loaded model from GPU VRAM immediately (keep_alive=0)."""
    endpoint = f"{ollama_url.rstrip('/')}/api/generate"
    payload = json.dumps({"model": model, "keep_alive": 0}).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return 200 <= resp.status < 300
    except Exception as exc:
        logger.debug("Ollama VRAM unload skipped (%s): %s", endpoint, exc)
        return False


def _is_service_process(proc: psutil.Process, service_name: str) -> bool:
    """Return True only if proc belongs to KhaOS Core, Brain, or Ollama — never user apps."""
    try:
        exe_name = (proc.name() or "").lower()
        cmdline = " ".join(proc.cmdline() or []).lower()
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return False

    if service_name == "khaos_core":
        return exe_name.startswith("python") and "khaos_core" in cmdline
    if service_name == "khaos_brain":
        return exe_name.startswith("python") and "khaos_brain" in cmdline
    if service_name == "ollama":
        return exe_name.startswith("ollama")
    return False


def _kill_pid_only(pid: int) -> None:
    """Terminate a single PID cleanly without killing its descendant user apps (/T omitted)."""
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/F"],
            creationflags=_CREATE_NO_WINDOW,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return
    try:
        psutil.Process(pid).terminate()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass


def _terminate_orphan_brain_processes() -> None:
    """Terminate any lingering khaos_brain processes to prevent duplicate audio/LLM loops."""
    for proc in psutil.process_iter(["pid", "cmdline"]):
        try:
            cmdline = proc.info.get("cmdline") or []
            joined = " ".join(cmdline)
            if "-m khaos_brain" in joined or (
                "-m" in cmdline and "khaos_brain" in cmdline
            ):
                _kill_pid_only(proc.pid)
        except Exception:
            continue


def _terminate_process(proc: Any, name: str) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
        if sys.platform == "win32" and isinstance(proc, subprocess.Popen):
            service_child_pids: list[int] = []
            try:
                parent = psutil.Process(proc.pid)
                for child in parent.children(recursive=True):
                    if _is_service_process(child, name):
                        service_child_pids.append(child.pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

            for child_pid in reversed(service_child_pids):
                _kill_pid_only(child_pid)
            _kill_pid_only(proc.pid)
            try:
                proc.wait(timeout=2.0)
            except Exception:
                pass
            return
        proc.terminate()
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2.0)
    except Exception as exc:
        logger.warning("Failed to terminate %s: %s", name, exc)


class ServiceManager:
    """Manages Ollama, KhaOS Core, and KhaOS Brain subprocesses cleanly."""

    def __init__(
        self,
        repo_root: Path,
        *,
        on_state_change: Callable[[ServiceState], None] | None = None,
        popen_fn: Callable[..., Any] = subprocess.Popen,
        http_ok_fn: Callable[[str], bool] = _http_get_ok,
        unload_fn: Callable[[str, str], bool] = unload_ollama_model,
        brain_startup_check_s: float = 1.5,
    ) -> None:
        self.repo_root = repo_root
        self._on_state_change = on_state_change
        self._popen = popen_fn
        self._http_ok = http_ok_fn
        self._unload = unload_fn
        self._brain_startup_check_s = brain_startup_check_s

        self._lock = threading.RLock()
        self.state: ServiceState = "stopped"
        self.last_error: str | None = None

        self._ollama_proc: Any = None
        self._core_proc: Any = None
        self._brain_proc: Any = None
        self._owns_ollama = False
        self._owns_core = False
        self._log_handles: list[Any] = []

    def _set_state(self, new_state: ServiceState) -> None:
        self.state = new_state
        if self._on_state_change is not None:
            try:
                self._on_state_change(new_state)
            except Exception:
                logger.exception("on_state_change callback failed")

    def _open_log(self, filename: str) -> Any:
        log_path = get_logs_dir() / filename
        handle = open(log_path, "a", encoding="utf-8", buffering=1)
        self._log_handles.append(handle)
        return handle

    def _close_logs(self) -> None:
        for handle in self._log_handles:
            try:
                handle.close()
            except Exception:
                pass
        self._log_handles.clear()

    def _child_env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        return env

    def _wait_until(self, check: Callable[[], bool], timeout_s: float) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if check():
                return True
            time.sleep(0.25)
        return check()

    def start_all(self) -> bool:
        """Start Ollama (if needed), Core (if needed), and Brain in background."""
        with self._lock:
            if self.state == "running":
                return True
            self.last_error = None
            self._set_state("starting")

            try:
                provider, ollama_url, _ = read_brain_llm_config()
                if provider == "ollama" and not self._http_ok(f"{ollama_url}/api/tags"):
                    ollama_exe = find_ollama_exe()
                    if ollama_exe is None:
                        raise RuntimeError("Ollama bulunamadı. Lütfen Ollama'yı kurun.")
                    log_h = self._open_log("ollama.log")
                    self._ollama_proc = self._popen(
                        [str(ollama_exe), "serve"],
                        stdout=log_h,
                        stderr=subprocess.STDOUT,
                        creationflags=_CREATE_NO_WINDOW,
                        env=self._child_env(),
                    )
                    self._owns_ollama = True
                    if not self._wait_until(
                        lambda: self._http_ok(f"{ollama_url}/api/tags"),
                        timeout_s=15.0,
                    ):
                        raise RuntimeError("Ollama servisi 15 sn içinde hazır olmadı.")

                health_url = read_core_health_url()
                if not self._http_ok(health_url):
                    core_py = get_venv_python(self.repo_root, "core")
                    core_log = self._open_log("core.log")
                    self._core_proc = self._popen(
                        [str(core_py), "-m", "khaos_core"],
                        cwd=str(self.repo_root / "core"),
                        stdout=core_log,
                        stderr=subprocess.STDOUT,
                        creationflags=_CREATE_NO_WINDOW,
                        env=self._child_env(),
                    )
                    self._owns_core = True
                    if not self._wait_until(
                        lambda: self._http_ok(health_url),
                        timeout_s=12.0,
                    ):
                        raise RuntimeError("KhaOS Core sunucusu hazır olmadı.")

                brain_py = get_venv_python(self.repo_root, "brain")
                brain_log = self._open_log("brain.log")
                self._brain_proc = self._popen(
                    [str(brain_py), "-m", "khaos_brain"],
                    cwd=str(self.repo_root / "brain"),
                    stdout=brain_log,
                    stderr=subprocess.STDOUT,
                    creationflags=_CREATE_NO_WINDOW,
                    env=self._child_env(),
                )
                if self._brain_startup_check_s > 0:
                    time.sleep(self._brain_startup_check_s)
                    if self._brain_proc.poll() is not None:
                        raise RuntimeError(
                            "KhaOS Brain başlatılamadı (brain.log dosyasını kontrol edin)"
                        )
                self._set_state("running")
                return True
            except Exception as exc:
                logger.exception("Failed to start KhaOS services")
                self.last_error = str(exc)
                self.stop_all()
                return False

    def stop_all(self) -> None:
        """Stop Brain/Core/Ollama and evict LLM from GPU VRAM (Game Mode)."""
        with self._lock:
            _terminate_process(self._brain_proc, "khaos_brain")
            self._brain_proc = None
            if self._popen is subprocess.Popen:
                _terminate_orphan_brain_processes()

            if self._owns_core:
                _terminate_process(self._core_proc, "khaos_core")
            self._core_proc = None
            self._owns_core = False

            provider, ollama_url, ollama_model = read_brain_llm_config()
            if provider == "ollama" or self._owns_ollama:
                self._unload(ollama_url, ollama_model)

            if self._owns_ollama:
                _terminate_process(self._ollama_proc, "ollama")
            self._ollama_proc = None
            self._owns_ollama = False

            self._close_logs()
            self._set_state("stopped")

    def restart_all(self) -> bool:
        """Restart all KhaOS services cleanly."""
        with self._lock:
            self.stop_all()
            return self.start_all()
