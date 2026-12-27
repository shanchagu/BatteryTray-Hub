"""Tray icon rendering and a small cache so HICONs are only re-created on change."""

from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

from .models import DeviceKind

SIZE = 64

COLOR_TEXT = "#FFFFFF"
COLOR_TEXT_UNKNOWN = "#9CA3AF"
COLOR_TEXT_URGENT = "#FCD34D"
COLOR_TEXT_CRITICAL = "#F87171"

BAR_OK = "#22C55E"
BAR_LOW = "#FBBF24"
BAR_CRITICAL = "#EF4444"
BAR_CHARGING = "#3B82F6"
BAR_STALE = "#6B7280"
BAR_TRACK = (255, 255, 255, 55)

KIND_COLORS = {
    DeviceKind.MOUSE: "#2563EB",
    DeviceKind.KEYBOARD: "#7C3AED",
    DeviceKind.HEADSET: "#0D9488",
    DeviceKind.GAMEPAD: "#EA580C",
    DeviceKind.OTHER: "#475569",
}
CHARGING_COLOR = "#3B82F6"


def _font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if bold:
        candidates = (
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\seguisb.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
        )
    else:
        candidates = (
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\segoeuisl.ttf",
            r"C:\Windows\Fonts\arial.ttf",
        )
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _cjk_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Microsoft YaHei for preview captions (the icon itself uses Latin only)."""
    candidates = (
        r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\simsun.ttc",
    )
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return _font(size, bold=bold)


def _premultiplied_downsample(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Premultiply -> LANCZOS downscale -> unpremultiply (avoids dark fringes)."""
    red, green, blue, alpha = image.split()
    prem = Image.merge(
        "RGBA",
        (
            ImageChops.multiply(red, alpha),
            ImageChops.multiply(green, alpha),
            ImageChops.multiply(blue, alpha),
            alpha,
        ),
    ).resize(size, Image.Resampling.LANCZOS)
    data = bytearray(prem.tobytes("raw", "RGBA"))
    for i in range(0, len(data), 4):
        a = data[i + 3]
        if a:
            data[i] = min(255, (data[i] * 255 + a // 2) // a)
            data[i + 1] = min(255, (data[i + 1] * 255 + a // 2) // a)
            data[i + 2] = min(255, (data[i + 2] * 255 + a // 2) // a)
    return Image.frombytes("RGBA", size, bytes(data))


def _draw_kind_badge(
    draw: ImageDraw.ImageDraw,
    kind: DeviceKind,
    *,
    ss: int,
) -> None:
    """Small letter badge (M/K/H/G) at the top-left, 18 px on the 64px canvas."""
    diameter = 18 * ss
    x0, y0 = 1 * ss, 1 * ss
    draw.ellipse(
        (x0, y0, x0 + diameter, y0 + diameter),
        fill=KIND_COLORS.get(kind, KIND_COLORS[DeviceKind.OTHER]),
    )
    font = _font(12 * ss, bold=True)
    draw.text(
        (x0 + diameter / 2, y0 + diameter / 2 - 0.5 * ss),
        kind.badge,
        font=font,
        fill="#FFFFFF",
        anchor="mm",
    )


def _draw_charge_badge(draw: ImageDraw.ImageDraw, *, ss: int) -> None:
    """Blue top-right badge with a hand-drawn lightning bolt (no glyph font)."""
    diameter = 18 * ss
    x0, y0 = (SIZE - 19) * ss, 1 * ss
    draw.ellipse((x0, y0, x0 + diameter, y0 + diameter), fill=CHARGING_COLOR)

    def point(px: float, py: float) -> tuple[float, float]:
        return (x0 + px * diameter, y0 + py * diameter)

    draw.polygon(
        [
            point(0.58, 0.12),
            point(0.24, 0.55),
            point(0.47, 0.55),
            point(0.40, 0.88),
            point(0.78, 0.42),
            point(0.54, 0.42),
            point(0.67, 0.12),
        ],
        fill="#FFFFFF",
    )


def make_icon(
    percent: int | None,
    charging: bool | None = None,
    *,
    kind: DeviceKind | None = None,
    urgent: bool = False,
    stale: bool = False,
) -> Image.Image:
    """Render a transparent 64px RGBA tray image.

    Layout: kind badge at top-left, charging bolt at top-right, big percentage
    in the middle and the familiar thin battery bar along the bottom.  A grey
    ``--`` / grey digits and bar means sleeping or no reading.
    """
    ss = 3
    canvas_size = SIZE * ss
    img = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    bar_h = 6 * ss
    bar_x0 = 2 * ss
    bar_x1 = (SIZE - 2) * ss
    bar_y1 = canvas_size
    bar_y0 = bar_y1 - bar_h
    bar_r = bar_h // 2

    if percent is None:
        text = "--"
        text_color = COLOR_TEXT_UNKNOWN
        bar_color = None
        pct = 0
        start_size = 48
    else:
        pct = max(0, min(100, int(percent)))
        text = str(pct)
        if stale:
            text_color = COLOR_TEXT_UNKNOWN
            bar_color = BAR_STALE
        elif charging:
            text_color = COLOR_TEXT
            bar_color = BAR_CHARGING
        elif pct <= 10:
            text_color = COLOR_TEXT_CRITICAL
            bar_color = BAR_CRITICAL
        elif urgent or pct <= 20:
            text_color = COLOR_TEXT_URGENT
            bar_color = BAR_LOW
        else:
            text_color = COLOR_TEXT
            bar_color = BAR_OK
        start_size = 48 if len(text) <= 2 else 38

    if kind is not None:
        _draw_kind_badge(draw, kind, ss=ss)
    if charging is True:
        _draw_charge_badge(draw, ss=ss)

    # Fit bold digits below the top badges and above the bottom bar.
    size = start_size * ss
    font = _font(size, bold=True)
    max_width = (SIZE - 4) * ss
    while size > 20 * ss and draw.textlength(text, font=font) > max_width:
        size -= 1
        font = _font(size, bold=True)

    draw.text(
        (canvas_size / 2, 37.5 * ss),
        text,
        font=font,
        fill=text_color,
        anchor="mm",
    )

    draw.rounded_rectangle((bar_x0, bar_y0, bar_x1, bar_y1 - 1), radius=bar_r, fill=BAR_TRACK)
    if bar_color is not None and pct > 0:
        min_fill_w = bar_h
        full_w = bar_x1 - bar_x0
        fill_w = max(min_fill_w, int(round(full_w * pct / 100.0)))
        draw.rounded_rectangle(
            (bar_x0, bar_y0, bar_x0 + fill_w, bar_y1 - 1),
            radius=bar_r,
            fill=bar_color,
        )

    return _premultiplied_downsample(img, (SIZE, SIZE))


def make_app_icon(size: int = 256) -> Image.Image:
    """Static blue battery + H mark used for the executable / shortcut."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    s = size / 256.0
    draw.rounded_rectangle(
        (int(10 * s), int(10 * s), int(246 * s), int(246 * s)),
        radius=int(56 * s),
        fill="#1D4ED8",
    )
    draw.rounded_rectangle(
        (int(42 * s), int(72 * s), int(188 * s), int(184 * s)),
        radius=int(22 * s),
        fill="white",
    )
    draw.rounded_rectangle(
        (int(196 * s), int(108 * s), int(224 * s), int(148 * s)),
        radius=int(8 * s),
        fill="white",
    )
    font = _font(int(88 * s), bold=True)
    draw.text(
        (int(115 * s), int(128 * s)),
        "H",
        font=font,
        fill="#1D4ED8",
        anchor="mm",
    )
    return img


def save_app_ico(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = make_app_icon(256)
    image.save(
        path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )


def save_preview(path: Path) -> None:
    """A README preview showing the hub states at a legible zoom."""
    states = [
        ("鼠标 85%", "在线 · 2.4G", make_icon(85, False, kind=DeviceKind.MOUSE)),
        (
            "键盘 91%",
            "休眠 · 保留上次读数",
            make_icon(91, None, kind=DeviceKind.KEYBOARD, stale=True),
        ),
        (
            "手柄 15%",
            "低电优先插队",
            make_icon(15, False, kind=DeviceKind.GAMEPAD, urgent=True),
        ),
        ("耳机 9%", "低电告急", make_icon(9, None, kind=DeviceKind.HEADSET, urgent=True)),
        (
            "鼠标 70%",
            "充电中",
            make_icon(70, True, kind=DeviceKind.MOUSE),
        ),
        ("无读数", "离线 / 暂无设备", make_icon(None, None, kind=None)),
    ]
    bg = "#1D2125"
    fg = "#E5E7EB"
    muted = "#9CA3AF"
    cell_w, cell_h = 196, 188
    preview = Image.new("RGB", (cell_w * len(states), cell_h), bg)
    d = ImageDraw.Draw(preview)
    label_font = _cjk_font(17, bold=True)
    sub_font = _cjk_font(12, bold=False)
    for i, (label, sublabel, icon) in enumerate(states):
        enlarged = icon.resize((96, 96), Image.Resampling.LANCZOS)
        x = i * cell_w + (cell_w - enlarged.width) // 2
        y = 22
        preview.paste(enlarged, (x, y), enlarged)
        d.text((i * cell_w + cell_w / 2, 138), label, font=label_font, fill=fg, anchor="mm")
        d.text((i * cell_w + cell_w / 2, 162), sublabel, font=sub_font, fill=muted, anchor="mm")
    path.parent.mkdir(parents=True, exist_ok=True)
    preview.save(path, format="PNG")


class IconCache:
    """LRU cache of rendered tray images.

    The caller compares the key with the last applied key and only assigns
    ``icon.icon`` when it changes, so HICON creation is limited to actual
    device/percentage/status changes rather than every timer tick.
    """

    def __init__(self, maxsize: int = 64) -> None:
        self.maxsize = maxsize
        self._cache: OrderedDict[tuple[object, ...], Image.Image] = OrderedDict()
        self._lock = threading.Lock()
        self.builds = 0
        self.hits = 0

    def get(
        self,
        percent: int | None,
        charging: bool | None,
        kind: DeviceKind | None,
        urgent: bool,
        stale: bool,
    ) -> Image.Image:
        key = (kind.value if kind else None, percent, charging, urgent, stale)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                self.hits += 1
                return cached
            image = make_icon(
                percent,
                charging,
                kind=kind,
                urgent=urgent,
                stale=stale,
            )
            self.builds += 1
            self._cache[key] = image
            self._cache.move_to_end(key)
            while len(self._cache) > self.maxsize:
                self._cache.popitem(last=False)
            return image
