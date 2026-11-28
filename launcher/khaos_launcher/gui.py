"""Tkinter desktop control panel with live voice command log viewer."""

from __future__ import annotations

import json
import os
import threading
import tkinter as tk
import urllib.request
from pathlib import Path
from tkinter import scrolledtext, ttk
from typing import Any

from khaos_launcher.manager import ServiceManager, ServiceState
from khaos_launcher.paths import get_logs_dir, read_brain_bridge_port, read_core_token
from khaos_launcher.startup import disable_startup, enable_startup, is_startup_enabled

_STATUS_UI: dict[ServiceState, tuple[str, str]] = {
    "running": ("● Çalışıyor (Hey KhaOS aktif)", "#22C55E"),
    "starting": ("● Başlatılıyor...", "#F59E0B"),
    "stopped": ("● Oyun Modu / Kapalı (GPU boş)", "#9CA3AF"),
}

_NOISY_SUBSTRINGS = (
    "faster_whisper: Processing audio",
    "faster_whisper: VAD filter",
    "httpx2: HTTP Request:",
    "httpx: HTTP Request:",
)


def classify_log_line(line: str) -> tuple[str, bool]:
    """Classify a brain.log line into (tag, is_non_wake_heard)."""
    stripped = line.strip()
    if not stripped:
        return ("skip", False)
    if any(tok in stripped for tok in _NOISY_SUBSTRINGS):
        return ("skip", False)
    if "Wake-word eşleşmedi, duyulan:" in stripped:
        return ("heard", True)
    if "🎤 Sen:" in stripped:
        return ("user", False)
    if "🤖 KhaOS:" in stripped:
        return ("assistant", False)
    if "⚡ Uyandırma" in stripped or "Wake-word + tek nefeste" in stripped:
        return ("wake", False)
    if "[ERROR]" in stripped or "[WARNING]" in stripped or "Komut algılanmadı" in stripped or "Traceback" in stripped:
        return ("warn", False)
    if (
        "STT hazır" in stripped
        or "KhaOS Brain dinlemede" in stripped
        or "BrainHttpBridge listening" in stripped
        or "Connected to KhaOS Core" in stripped
        or "Wake ack audio cached" in stripped
    ):
        return ("info", False)
    return ("plain", False)


def _format_display_line(line: str) -> str:
    stripped = line.rstrip("\r\n")
    # Shorten noisy logger prefix on recognized user/assistant lines while keeping timestamp
    if "Wake-word eşleşmedi, duyulan:" in stripped:
        idx = stripped.find("Wake-word eşleşmedi, duyulan:")
        ts = stripped[:19] if len(stripped) >= 19 else ""
        return f"[{ts}] (Uyandırma yok) {stripped[idx + len('Wake-word eşleşmedi, '):]}"
    return stripped


class KhaOSDashboardWindow:
    """Dark-themed desktop window that hides to tray on close ('X')."""

    def __init__(
        self,
        manager: ServiceManager,
        startup_target: Path,
        *,
        ico_path: Path | None = None,
    ) -> None:
        self._manager = manager
        self._startup_target = startup_target
        self._worker_lock = threading.Lock()
        self._log_offset = 0
        self._last_log_size = 0
        self._polling = True

        self._root = tk.Tk()
        self._root.title("KhaOS — Sesli Asistan & Kontrol Paneli")
        self._root.geometry("820x540")
        self._root.minsize(640, 420)
        self._root.configure(bg="#0D1117")
        if ico_path and ico_path.exists():
            try:
                self._root.iconbitmap(str(ico_path))
            except Exception:
                pass

        # Closing window hides to system tray; only Tray -> Çıkış terminates KhaOS.
        self._root.protocol("WM_DELETE_WINDOW", self.hide)

        self._show_heard_var = tk.BooleanVar(value=True)
        self._startup_var = tk.BooleanVar(value=is_startup_enabled())

        self._build_ui()
        self._seed_initial_log()
        self.set_state(self._manager.state)
        self._schedule_poll()

    def _build_ui(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

        top = tk.Frame(self._root, bg="#161B22", padx=12, pady=10)
        top.pack(fill=tk.X)

        self._status_lbl = tk.Label(
            top,
            text="● Başlatılıyor...",
            fg="#F59E0B",
            bg="#161B22",
            font=("Segoe UI", 10, "bold"),
        )
        self._status_lbl.pack(side=tk.LEFT)

        btn_frame = tk.Frame(top, bg="#161B22")
        btn_frame.pack(side=tk.RIGHT)

        self._start_btn = tk.Button(
            btn_frame,
            text="Başlat",
            command=lambda: self._run_bg(self._manager.start_all),
            bg="#1F6FEB",
            fg="white",
            relief=tk.FLAT,
            padx=10,
            pady=4,
        )
        self._start_btn.pack(side=tk.LEFT, padx=4)

        self._stop_btn = tk.Button(
            btn_frame,
            text="Oyun Modu (GPU Boşalt)",
            command=lambda: self._run_bg(self._manager.stop_all),
            bg="#30363D",
            fg="#F9FAFB",
            relief=tk.FLAT,
            padx=10,
            pady=4,
        )
        self._stop_btn.pack(side=tk.LEFT, padx=4)

        self._restart_btn = tk.Button(
            btn_frame,
            text="Yeniden Başlat",
            command=lambda: self._run_bg(self._manager.restart_all),
            bg="#30363D",
            fg="#F9FAFB",
            relief=tk.FLAT,
            padx=10,
            pady=4,
        )
        self._restart_btn.pack(side=tk.LEFT, padx=4)

        sub = tk.Frame(self._root, bg="#0D1117", padx=12, pady=6)
        sub.pack(fill=tk.X)

        tk.Checkbutton(
            sub,
            text="Tüm duyulanları göster (uyandırmasız sesler dahil)",
            variable=self._show_heard_var,
            bg="#0D1117",
            fg="#C9D1D9",
            selectcolor="#161B22",
            activebackground="#0D1117",
            activeforeground="#FFFFFF",
        ).pack(side=tk.LEFT)

        tk.Checkbutton(
            sub,
            text="Windows Başlangıcında Çalıştır",
            variable=self._startup_var,
            command=self._on_toggle_startup,
            bg="#0D1117",
            fg="#C9D1D9",
            selectcolor="#161B22",
            activebackground="#0D1117",
            activeforeground="#FFFFFF",
        ).pack(side=tk.RIGHT)

        self._log_box = scrolledtext.ScrolledText(
            self._root,
            bg="#0B0F15",
            fg="#E6EDF3",
            insertbackground="#E6EDF3",
            font=("Consolas", 10),
            relief=tk.FLAT,
            padx=10,
            pady=8,
            state=tk.DISABLED,
            wrap=tk.WORD,
        )
        self._log_box.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 8))

        self._log_box.tag_configure("user", foreground="#60A5FA", font=("Consolas", 10, "bold"))
        self._log_box.tag_configure("assistant", foreground="#34D399", font=("Consolas", 10, "bold"))
        self._log_box.tag_configure("wake", foreground="#FBBF24", font=("Consolas", 10, "bold"))
        self._log_box.tag_configure("heard", foreground="#8B949E")
        self._log_box.tag_configure("warn", foreground="#F87171")
        self._log_box.tag_configure("info", foreground="#38BDF8")
        self._log_box.tag_configure("plain", foreground="#C9D1D9")

        bottom = tk.Frame(self._root, bg="#161B22", padx=12, pady=8)
        bottom.pack(fill=tk.X)

        self._cmd_entry = tk.Entry(
            bottom,
            bg="#0D1117",
            fg="#E6EDF3",
            insertbackground="#E6EDF3",
            relief=tk.FLAT,
            font=("Segoe UI", 10),
        )
        self._cmd_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=5, padx=(0, 8))
        self._cmd_entry.bind("<Return>", lambda _ev: self._send_text_command())

        tk.Button(
            bottom,
            text="Gönder",
            command=self._send_text_command,
            bg="#00E5A3",
            fg="#0D1117",
            font=("Segoe UI", 9, "bold"),
            relief=tk.FLAT,
            padx=12,
            pady=4,
        ).pack(side=tk.LEFT, padx=(0, 6))

        tk.Button(
            bottom,
            text="Temizle",
            command=self._clear_log_view,
            bg="#30363D",
            fg="#E6EDF3",
            relief=tk.FLAT,
            padx=8,
            pady=4,
        ).pack(side=tk.LEFT, padx=(0, 6))

        tk.Button(
            bottom,
            text="Loglar",
            command=self._open_logs,
            bg="#30363D",
            fg="#E6EDF3",
            relief=tk.FLAT,
            padx=8,
            pady=4,
        ).pack(side=tk.LEFT, padx=(0, 6))

        tk.Button(
            bottom,
            text="Tepsiye Gizle",
            command=self.hide,
            bg="#30363D",
            fg="#E6EDF3",
            relief=tk.FLAT,
            padx=8,
            pady=4,
        ).pack(side=tk.LEFT)

    def _run_bg(self, fn: Any) -> None:
        def _worker() -> None:
            with self._worker_lock:
                fn()

        threading.Thread(target=_worker, daemon=True).start()

    def _on_toggle_startup(self) -> None:
        if self._startup_var.get():
            enable_startup(self._startup_target)
        else:
            disable_startup()

    def _open_logs(self) -> None:
        logs = get_logs_dir()
        if hasattr(os, "startfile"):
            os.startfile(str(logs))

    def _clear_log_view(self) -> None:
        self._log_box.configure(state=tk.NORMAL)
        self._log_box.delete("1.0", tk.END)
        self._log_box.configure(state=tk.DISABLED)

    def _append_line(self, text: str, tag: str) -> None:
        self._log_box.configure(state=tk.NORMAL)
        self._log_box.insert(tk.END, text + "\n", tag)
        self._log_box.see(tk.END)
        self._log_box.configure(state=tk.DISABLED)

    def _seed_initial_log(self) -> None:
        log_path = get_logs_dir() / "brain.log"
        if not log_path.exists():
            return
        try:
            raw = log_path.read_text(encoding="utf-8", errors="replace")
            lines = raw.splitlines()[-40:]
            for line in lines:
                tag, is_heard = classify_log_line(line)
                if tag == "skip":
                    continue
                if is_heard and not self._show_heard_var.get():
                    continue
                self._append_line(_format_display_line(line), tag)
            size = log_path.stat().st_size
            self._log_offset = size
            self._last_log_size = size
        except OSError:
            pass

    def _poll_brain_log(self) -> None:
        log_path = get_logs_dir() / "brain.log"
        if log_path.exists():
            try:
                size = log_path.stat().st_size
                if size < self._last_log_size:
                    self._log_offset = 0
                self._last_log_size = size
                if size > self._log_offset:
                    with open(log_path, "rb") as fh:
                        fh.seek(self._log_offset)
                        chunk = fh.read()
                        self._log_offset = fh.tell()
                    text = chunk.decode("utf-8", errors="replace")
                    for line in text.splitlines():
                        tag, is_heard = classify_log_line(line)
                        if tag == "skip":
                            continue
                        if is_heard and not self._show_heard_var.get():
                            continue
                        self._append_line(_format_display_line(line), tag)
            except OSError:
                pass

    def _schedule_poll(self) -> None:
        if not self._polling:
            return
        self._poll_brain_log()
        self._root.after(300, self._schedule_poll)

    def _send_text_command(self) -> None:
        text = self._cmd_entry.get().strip()
        if not text:
            return
        self._cmd_entry.delete(0, tk.END)
        self._append_line(f"🎤 Sen (Panel): {text}", "user")

        def _worker() -> None:
            port = read_brain_bridge_port()
            token = read_core_token() or ""
            url = f"http://127.0.0.1:{port}/ask"
            payload = json.dumps({"text": text}).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "X-KhaOS-Token": token,
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=120) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    reply = str(data.get("reply") or "Tamam.")
                    self._root.after(0, lambda: self._append_line(f"🤖 KhaOS: {reply}", "assistant"))
            except Exception as exc:
                self._root.after(
                    0,
                    lambda: self._append_line(f"Hata (Brain :8767 erişilemedi): {exc}", "warn"),
                )

        threading.Thread(target=_worker, daemon=True).start()

    def set_state(self, state: ServiceState) -> None:
        """Update status label and buttons on the Tkinter UI thread."""
        def _apply() -> None:
            label, color = _STATUS_UI.get(state, ("● Bilinmiyor", "#9CA3AF"))
            self._status_lbl.configure(text=label, fg=color)
            self._start_btn.configure(state=tk.NORMAL if state == "stopped" else tk.DISABLED)
            self._stop_btn.configure(state=tk.NORMAL if state != "stopped" else tk.DISABLED)
            self._startup_var.set(is_startup_enabled())

        try:
            self._root.after(0, _apply)
        except Exception:
            pass

    def show(self) -> None:
        """Restore and focus the window."""
        self._root.deiconify()
        self._root.state("normal")
        self._root.lift()
        self._root.focus_force()

    def show_threadsafe(self) -> None:
        """Schedule show() safely from any background thread."""
        try:
            self._root.after(0, self.show)
        except Exception:
            pass

    def hide(self) -> None:
        """Hide window to system tray while keeping KhaOS running."""
        self._root.withdraw()

    def destroy_threadsafe(self) -> None:
        """Close the Tkinter mainloop cleanly when exiting from system tray."""
        self._polling = False
        try:
            self._root.after(0, self._root.destroy)
        except Exception:
            pass

    def mainloop(self, *, start_minimized: bool = False) -> None:
        """Run Tkinter main event loop."""
        if start_minimized:
            self.hide()
        else:
            self.show()
        self._root.mainloop()
