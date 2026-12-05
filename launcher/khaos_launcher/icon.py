"""Programmatic JARVIS Arc-Reactor tray icon and .ico generator with 'Khaos' wordmark."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw, ImageFilter, ImageFont

StateKind = Literal["running", "starting", "stopped"]

_STATE_COLORS: dict[str, tuple[int, int, int, int]] = {
    "running": (34, 211, 238, 255),    # Electric JARVIS Cyan
    "starting": (245, 158, 11, 255),   # Amber
    "stopped": (107, 114, 128, 255),   # Slate Gray
}

_BADGE_DOT_COLORS: dict[str, tuple[int, int, int, int]] = {
    "running": (34, 197, 94, 255),     # Green
    "starting": (245, 158, 11, 255),   # Amber
    "stopped": (107, 114, 128, 255),   # Gray
}

_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\bahnschrift.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
)


def _load_bold_font(px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for font_path in _FONT_CANDIDATES:
        if Path(font_path).is_file():
            try:
                return ImageFont.truetype(font_path, size=max(10, px))
            except OSError:
                continue
    return ImageFont.load_default()


def _fit_centered_text(
    text: str,
    max_width: float,
    start_px: int,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    probe_img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    probe_draw = ImageDraw.Draw(probe_img)
    px = max(12, start_px)
    while px > 12:
        font = _load_bold_font(px)
        bbox = probe_draw.textbbox((0, 0), text, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            return font
        px = int(px * 0.90)
    return _load_bold_font(12)


def create_app_logo_image(
    size: int = 256,
    *,
    accent_rgba: tuple[int, int, int, int] = (34, 211, 238, 255),
    show_status_dot: bool = False,
    dot_rgba: tuple[int, int, int, int] = (34, 197, 94, 255),
) -> Image.Image:
    """Render a high-contrast JARVIS Arc-Reactor badge with centered 'Khaos' wordmark."""
    work = max(256, size * 4)
    canvas = Image.new("RGBA", (work, work), (0, 0, 0, 0))

    r, g, b, _ = accent_rgba
    cx = work / 2.0
    cy = work / 2.0
    pad = work * 0.04

    # Soft outer cyan halo
    glow_layer = Image.new("RGBA", (work, work), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(glow_layer)
    g_draw.ellipse(
        (pad, pad, work - pad, work - pad),
        fill=(r, g, b, 70),
    )
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=work * 0.045))
    canvas.alpha_composite(glow_layer)

    draw = ImageDraw.Draw(canvas)

    # Outer dark obsidian circular shield
    outer_r = work * 0.44
    draw.ellipse(
        (cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r),
        fill=(6, 10, 20, 255),
        outline=(r, g, b, 225),
        width=max(2, int(work * 0.022)),
    )

    # Subtle radial reactor core illumination behind text
    inner_glow = Image.new("RGBA", (work, work), (0, 0, 0, 0))
    ig_draw = ImageDraw.Draw(inner_glow)
    core_bg_r = work * 0.25
    ig_draw.ellipse(
        (cx - core_bg_r, cy - core_bg_r, cx + core_bg_r, cy + core_bg_r),
        fill=(r, g, b, 95),
    )
    inner_glow = inner_glow.filter(ImageFilter.GaussianBlur(radius=work * 0.06))
    canvas.alpha_composite(inner_glow)

    draw = ImageDraw.Draw(canvas)

    # 36 fine JARVIS telemetry tick marks around perimeter
    tick_outer = outer_r * 0.94
    tick_inner = outer_r * 0.87
    for idx in range(36):
        ang = math.radians(idx * 10.0)
        is_major = idx % 3 == 0
        t_in = tick_inner - (work * 0.015 if is_major else 0)
        x1 = cx + math.cos(ang) * t_in
        y1 = cy + math.sin(ang) * t_in
        x2 = cx + math.cos(ang) * tick_outer
        y2 = cy + math.sin(ang) * tick_outer
        draw.line(
            [(x1, y1), (x2, y2)],
            fill=(186, 230, 253, 210 if is_major else 105),
            width=max(1, int(work * (0.008 if is_major else 0.004))),
        )

    # 3 bold segmented Arc-Reactor energy arcs + ice-white highlights
    arc_r = work * 0.345
    arc_box = (cx - arc_r, cy - arc_r, cx + arc_r, cy + arc_r)
    arc_w = max(3, int(work * 0.032))
    hi_w = max(1, int(work * 0.011))
    for deg_start in (20, 140, 260):
        draw.arc(arc_box, start=deg_start, end=deg_start + 82, fill=(r, g, b, 240), width=arc_w)
        draw.arc(arc_box, start=deg_start + 6, end=deg_start + 76, fill=(224, 242, 254, 240), width=hi_w)

    # Counter-rotating indigo/violet inner technical ring segments
    indigo_r = work * 0.285
    indigo_box = (cx - indigo_r, cy - indigo_r, cx + indigo_r, cy + indigo_r)
    indigo_w = max(2, int(work * 0.014))
    for deg_start in (68, 188, 308):
        draw.arc(indigo_box, start=deg_start, end=deg_start + 74, fill=(129, 140, 248, 225), width=indigo_w)

    # Inner dark glass center ring so 'Khaos' pops crisply
    glass_r = work * 0.255
    draw.ellipse(
        (cx - glass_r, cy - glass_r, cx + glass_r, cy + glass_r),
        fill=(7, 11, 22, 242),
        outline=(r, g, b, 185),
        width=max(1, int(work * 0.009)),
    )

    # Render 'Khaos' on icon sizes >= 40px, and sharp 'K' on tiny 16..32px tray icons
    label = "Khaos" if size >= 40 else "K"
    target_w = glass_r * (1.62 if len(label) > 1 else 0.92)
    font = _fit_centered_text(label, max_width=target_w, start_px=int(work * (0.19 if len(label) > 1 else 0.28)))

    bbox = draw.textbbox((0, 0), label, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    tx = cx - tw / 2.0 - bbox[0]
    ty = cy - th / 2.0 - bbox[1]

    # Subtle cyan glow halo behind wordmark
    text_glow = Image.new("RGBA", (work, work), (0, 0, 0, 0))
    tg_draw = ImageDraw.Draw(text_glow)
    tg_draw.text((tx, ty), label, font=font, fill=(r, g, b, 210))
    text_glow = text_glow.filter(ImageFilter.GaussianBlur(radius=work * 0.018))
    canvas.alpha_composite(text_glow)

    draw = ImageDraw.Draw(canvas)
    draw.text((tx, ty), label, font=font, fill=(248, 250, 252, 255))

    if show_status_dot:
        dot_r = work * 0.115
        dx = work - dot_r - pad * 1.4
        dy = work - dot_r - pad * 1.4
        draw.ellipse(
            (dx - dot_r, dy - dot_r, dx + dot_r, dy + dot_r),
            fill=dot_rgba,
            outline=(6, 10, 20, 255),
            width=max(2, int(work * 0.025)),
        )

    return canvas.resize((size, size), Image.Resampling.LANCZOS)


def create_status_image(state: StateKind = "running", size: int = 64) -> Image.Image:
    """Render a crisp JARVIS Arc-Reactor KhaOS icon with state tint and status dot."""
    accent = _STATE_COLORS.get(state, _STATE_COLORS["stopped"])
    dot = _BADGE_DOT_COLORS.get(state, _BADGE_DOT_COLORS["stopped"])
    return create_app_logo_image(
        size=size,
        accent_rgba=accent,
        show_status_dot=True,
        dot_rgba=dot,
    )


def save_ico(path: Path) -> Path:
    """Generate a multi-resolution Windows .ico file featuring the JARVIS 'Khaos' logo."""
    path.parent.mkdir(parents=True, exist_ok=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    frames = [create_app_logo_image(size=s, show_status_dot=False) for s in sizes]
    frames[-1].save(
        path,
        format="ICO",
        append_images=frames[:-1],
    )
    return path
