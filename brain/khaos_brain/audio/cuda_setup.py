"""Windows NVIDIA CUDA DLL search path helper for CTranslate2 / faster-whisper."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

_REGISTERED_DIRS: list[Path] = []
_DLL_HANDLES: list[object] = []


def add_nvidia_dll_dirs() -> list[Path]:
    """Register site-packages/nvidia/*/bin directories on Windows before importing faster_whisper."""
    if sys.platform != "win32":
        return []

    spec = importlib.util.find_spec("nvidia")
    if spec is None or not spec.submodule_search_locations:
        return []

    added: list[Path] = []
    current_path = os.environ.get("PATH", "")
    path_parts = [p for p in current_path.split(os.pathsep) if p]

    for root in spec.submodule_search_locations:
        root_path = Path(root)
        if not root_path.is_dir():
            continue
        for child in sorted(root_path.iterdir()):
            bin_dir = child / "bin"
            if not bin_dir.is_dir():
                continue
            resolved = bin_dir.resolve()
            if resolved not in _REGISTERED_DIRS:
                if hasattr(os, "add_dll_directory"):
                    _DLL_HANDLES.append(os.add_dll_directory(str(resolved)))
                _REGISTERED_DIRS.append(resolved)
            bin_str = str(resolved)
            if bin_str not in path_parts:
                path_parts.insert(0, bin_str)
            added.append(resolved)

    os.environ["PATH"] = os.pathsep.join(path_parts)
    return added
