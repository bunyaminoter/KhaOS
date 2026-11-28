"""Programmatic tray icon and .ico generator for KhaOS Launcher."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw

StateKind = Literal["running", "starting", "stopped"]

_STATE_COLORS: dict[str, tuple[int, int, int, int]] = {
    "running": (34, 197, 94, 255),    # Green
    "starting": (245, 158, 11, 255),  # Amber
    "stopped": (107, 114, 128, 255),  # Gray
}


def create_status_image(state: StateKind = "running", size: int = 64) -> Image.Image:
    """Render a crisp KhaOS 'K' emblem icon with a colored status ring/badge."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = max(2, size // 16)
    accent = _STATE_COLORS.get(state, _STATE_COLORS["stopped"])

    # Dark circular badge with colored status ring
    draw.ellipse(
        (pad, pad, size - pad, size - pad),
        fill=(18, 22, 31, 255),
        outline=accent,
        width=max(2, size // 12),
    )

    # Stylized 'K' strokes in crisp white
    stroke = max(2, size // 9)
    left_x = int(size * 0.32)
    top_y = int(size * 0.26)
    bot_y = int(size * 0.74)
    mid_y = int(size * 0.50)
    right_x = int(size * 0.70)

    white = (243, 244, 246, 255)
    draw.line([(left_x, top_y), (left_x, bot_y)], fill=white, width=stroke)
    draw.line([(left_x, mid_y), (right_x, top_y)], fill=white, width=stroke)
    draw.line([(left_x, mid_y), (right_x, bot_y)], fill=white, width=stroke)

    # Small status dot in bottom-right corner
    dot_r = max(3, size // 7)
    cx = size - dot_r - pad
    cy = size - dot_r - pad
    draw.ellipse(
        (cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r),
        fill=accent,
        outline=(18, 22, 31, 255),
        width=max(1, size // 24),
    )

    return img


def save_ico(path: Path) -> Path:
    """Generate a multi-resolution Windows .ico file for KhaOS.exe."""
    path.parent.mkdir(parents=True, exist_ok=True)
    base = create_status_image("running", size=256)
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    base.save(path, format="ICO", sizes=sizes)
    return path
