"""Build KhaOS.exe via PyInstaller, copy to Desktop, and register Windows startup."""

from __future__ import annotations

import ctypes
import shutil
import subprocess
import sys
from pathlib import Path

from khaos_launcher.icon import save_ico
from khaos_launcher.paths import save_launcher_repo_root
from khaos_launcher.startup import enable_startup


def _get_desktop_dir() -> Path:
    if sys.platform == "win32":
        buf = ctypes.create_unicode_buffer(260)
        # CSIDL_DESKTOPDIRECTORY = 0x0010
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf) == 0 and buf.value:
            return Path(buf.value)
    return Path.home() / "Desktop"


def main() -> None:
    launcher_dir = Path(__file__).resolve().parents[1]
    repo_root = launcher_dir.parent
    build_dir = launcher_dir / "build"
    dist_dir = launcher_dir / "dist"
    ico_path = build_dir / "khaos.ico"
    entry = launcher_dir / "khaos_launcher" / "__main__.py"

    print(f"Generating icon: {ico_path}")
    save_ico(ico_path)

    ui_dir = launcher_dir / "khaos_launcher" / "ui"
    add_data_arg = f"{ui_dir};khaos_launcher/ui"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--onefile",
        "--noconsole",
        "--name",
        "KhaOS",
        "--icon",
        str(ico_path),
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(build_dir / "pyinstaller"),
        "--specpath",
        str(build_dir),
        "--add-data",
        add_data_arg,
        "--collect-all",
        "webview",
        "--collect-all",
        "pythonnet",
        "--collect-all",
        "clr_loader",
        "--hidden-import",
        "pystray._win32",
        "--hidden-import",
        "PIL.Image",
        "--hidden-import",
        "PIL.ImageDraw",
        "--hidden-import",
        "psutil",
        str(entry),
    ]
    print("Running PyInstaller...")
    subprocess.run(cmd, cwd=str(launcher_dir), check=True)

    dist_exe = dist_dir / "KhaOS.exe"
    if not dist_exe.exists():
        raise FileNotFoundError(f"Expected EXE not produced: {dist_exe}")

    desktop_exe = _get_desktop_dir() / "KhaOS.exe"
    try:
        shutil.copy2(dist_exe, desktop_exe)
        print(f"Copied EXE to Desktop: {desktop_exe}")
        if sys.platform == "win32":
            try:
                # SHCNE_ASSOCCHANGED (0x08000000) refreshes Explorer's cached EXE icon immediately.
                ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
            except Exception:
                pass
    except PermissionError:
        print(
            f"NOTE: {desktop_exe} is currently running and locked by Windows. "
            f"Exit the running KhaOS tray app and copy {dist_exe} to Desktop."
        )

    cfg_path = save_launcher_repo_root(repo_root)
    print(f"Saved launcher config: {cfg_path}")

    enable_startup(dist_exe, args="--minimized")
    print(f"Registered Windows startup entry -> {dist_exe} --minimized")


if __name__ == "__main__":
    main()
