"""Windows system telemetry, power management, brightness, and app lifecycle."""

from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
from typing import Any

import psutil
import screen_brightness_control as sbc

_URI_PATTERN = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:(?://.*)?$")


class WindowsSystemBackend:
    """Concrete Windows system backend."""

    def get_stats(self) -> dict[str, Any]:
        cpu_percent = psutil.cpu_percent(interval=0.1)
        mem = psutil.virtual_memory()
        battery = psutil.sensors_battery()
        battery_info: dict[str, Any] | None = None
        if battery is not None:
            battery_info = {
                "percent": round(battery.percent, 1),
                "plugged_in": bool(battery.power_plugged),
                "secs_left": battery.secsleft if battery.secsleft >= 0 else None,
            }
        return {
            "cpu_percent": round(cpu_percent, 1),
            "ram_percent": round(mem.percent, 1),
            "ram_used_gb": round(mem.used / (1024**3), 2),
            "ram_total_gb": round(mem.total / (1024**3), 2),
            "battery": battery_info,
        }

    def lock(self) -> None:
        ok = ctypes.windll.user32.LockWorkStation()
        if not ok:
            raise RuntimeError("LockWorkStation failed")

    def sleep(self) -> None:
        ok = ctypes.windll.powrprof.SetSuspendState(0, 1, 0)
        if not ok:
            raise RuntimeError("SetSuspendState failed")

    def shutdown(self, delay_s: int = 60) -> None:
        subprocess.run(["shutdown", "/s", "/t", str(int(delay_s))], check=True, shell=False)

    def cancel_shutdown(self) -> None:
        subprocess.run(["shutdown", "/a"], check=True, shell=False)

    def get_brightness(self) -> dict[str, Any]:
        levels = sbc.get_brightness()
        if not levels:
            raise RuntimeError("No controllable displays found")
        return {"level": int(levels[0]), "displays": [int(x) for x in levels]}

    def set_brightness(self, level: int) -> dict[str, Any]:
        clamped = max(0, min(100, int(level)))
        sbc.set_brightness(clamped)
        return self.get_brightness()

    def open_app(self, launch: str) -> dict[str, Any]:
        if _URI_PATTERN.match(launch):
            os.startfile(launch)  # noqa: S606 - whitelisted alias URI only
            return {"launched": launch, "method": "uri"}

        resolved = shutil.which(launch)
        if resolved:
            proc = subprocess.Popen([resolved], shell=False)
            return {"launched": launch, "pid": proc.pid, "method": "popen"}

        os.startfile(launch)  # noqa: S606 - whitelisted alias fallback
        return {"launched": launch, "method": "startfile"}

    def close_app(self, process_name: str) -> dict[str, Any]:
        target = process_name.lower()
        terminated = 0
        for proc in psutil.process_iter(["pid", "name"]):
            try:
                name = (proc.info.get("name") or "").lower()
                if name == target:
                    proc.terminate()
                    terminated += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return {"process": process_name, "closed_count": terminated}
