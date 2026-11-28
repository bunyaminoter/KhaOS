"""Windows HKCU Run startup registry helpers."""

from __future__ import annotations

import sys
from pathlib import Path

STARTUP_VALUE_NAME = "KhaOS"
DEFAULT_RUN_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def is_startup_enabled(
    *,
    value_name: str = STARTUP_VALUE_NAME,
    subkey: str = DEFAULT_RUN_SUBKEY,
) -> bool:
    """Return True if KhaOS startup entry exists in HKCU Run."""
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, value_name)
            return bool(val)
    except FileNotFoundError:
        return False


def enable_startup(
    exe_path: Path | str,
    *,
    args: str = "--minimized",
    value_name: str = STARTUP_VALUE_NAME,
    subkey: str = DEFAULT_RUN_SUBKEY,
) -> None:
    """Register KhaOS.exe to launch automatically at Windows user logon."""
    if sys.platform != "win32":
        return
    import winreg

    command = f'"{Path(exe_path).resolve()}"'
    if args.strip():
        command = f"{command} {args.strip()}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, subkey) as key:
        winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, command)


def disable_startup(
    *,
    value_name: str = STARTUP_VALUE_NAME,
    subkey: str = DEFAULT_RUN_SUBKEY,
) -> None:
    """Remove KhaOS startup entry from HKCU Run."""
    if sys.platform != "win32":
        return
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, value_name)
    except FileNotFoundError:
        return
