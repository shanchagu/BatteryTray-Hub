"""Native-pixel minimal tray icons: bold percentage digits + a bottom state bar.

There is deliberately no supersampling/downsampling step for tray icons: the
pixel grid comes from ``GetSystemMetrics(SM_CXSMICON)`` (24 px at 150 % DPI on
this machine) and every shape/text position is integer aligned.

Visual language
---------------
* No top badges, no background disc, no outer ring.  The icon is just big bold
  digits over a thin bottom progress bar, like a classic Windows tray meter.
* Device identity is the **normal bar colour**: blue mouse, purple keyboard,
  teal headset, orange gamepad.
* Low battery colours **the digits and the bar together**: amber <=15 %, red
  <=10 %.  Charging keeps the digits, but turns the bar bright blue.
* A stale (sleeping) cached reading uses grey digits and a grey bar.  With no
  reading the digits are grey ``--`` and only the track is drawn.
* Text is not padded with leading zeros: ``9`` stays one larger glyph and
  ``85`` two; ``100`` keeps three digits and shrinks just enough to fit.
* There are always two native pixels between the digit ink and the bar.
"""

from __future__ import annotations

import ctypes
import os
import threading
from collections import OrderedDict
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .models import (
    CRITICAL_BATTERY_LEVEL,
    LOW_BATTERY_LEVEL,
    DeviceKind,
)

DEFAULT_ICON_SIZE = 24
SM_CXSMICON = 49
SM_CYSMICON = 50

BAR_HEIGHT_RATIO = 0.10
BAR_SIDE_MARGIN_RATIO = 0.04
TEXT_BAR_GAP = 2
TEXT_HEIGHT_RATIO = 0.70
TEXT_SIDE_MARGIN = 1
MAX_FONT_SCALE = 1.25

COLOR_TEXT = "#FFFFFF"
COLOR_TEXT_UNKNOWN = "#9CA3AF"

# device -> normal progress-bar fill
DEVICE_BAR_COLORS: dict[DeviceKind, str] = {
    DeviceKind.MOUSE: "#3B82F6",
    DeviceKind.KEYBOARD: "#A855F7",
    DeviceKind.HEADSET: "#14B8A6",
    DeviceKind.GAMEPAD: "#F97316",
    DeviceKind.OTHER: "#94A3B8",
}
OTHER_BAR = "#94A3B8"
BAR_TRACK = (255, 255, 255, 55)

WARN_LOW = "#FBBF24"
WARN_CRITICAL = "#F87171"
BAR_CHARGING = "#38BDF8"
BAR_STALE = "#6B7280"


def get_system_icon_size() -> int:
    """Return the real small-icon edge in physical pixels for this DPI.

    Called after per-monitor-v2 DPI awareness has been set.  Windows tray
    icons are 16 px at 100 %, 24 px at 150 %, 32 px at 200 %; drawing on that
    grid avoids the blur of rendering large and shrinking.  A sane fallback
    keeps tests and non-Windows environments working.
    """
    if os.name == "nt":
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            cx = int(user32.GetSystemMetrics(SM_CXSMICON))
            cy = int(user32.GetSystemMetrics(SM_CYSMICON))
            size = max(cx, cy) if cx > 0 and cy > 0 else (cx or cy)
            if 16 <= size <= 128:
                return size
        except (AttributeError, OSError, ValueError):
            pass
    return DEFAULT_ICON_SIZE


def _font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """General UI/preview font (not used for tray digits)."""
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
    """Microsoft YaHei for README preview captions (icons themselves use Latin digits)."""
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


def _tray_digit_font(pixel_size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Tiny-size font: Bahnschrift Bold Condensed (DIN-like), then Segoe UI Bold."""
    bahnschrift = Path(r"C:\Windows\Fonts\bahnschrift.ttf")
    try:
        font = ImageFont.truetype(str(bahnschrift), pixel_size)
        try:
            font.set_variation_by_axes([700, 75])  # Bold Condensed
        except (AttributeError, OSError, ValueError):
            try:
                font.set_variation_by_name("Bold Condensed")
            except (AttributeError, OSError, ValueError):
                pass
        return font
    except OSError:
        pass
    for candidate in (
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\seguisb.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
    ):
        try:
            return ImageFont.truetype(candidate, pixel_size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=pixel_size)
    except TypeError:
        return ImageFont.load_default()


def _fit_tray_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    *,
    max_width: int,
    max_height: int,
    max_font_size: int,
) -> tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, tuple[int, int, int, int]]:
    """Largest native pixel font that fits; all positions stay integral."""
    size = max(6, int(max_font_size))
    while True:
        font = _tray_digit_font(size)
        bbox = draw.textbbox((0, 0), text, font=font)
        width = bbox[2] - bbox[0]
        height = bbox[3] - bbox[1]
        if size <= 6 or (width <= max_width and height <= max_height):
            return font, bbox
        size -= 1


def tray_digit_text(percent: int | None) -> str:
    """Percentage-only centre label: no leading zero, 100 stays 100."""
    if percent is None:
        return "--"
    return str(max(0, min(100, int(percent))))


def make_icon(
    percent: int | None,
    charging: bool | None = None,
    *,
    kind: DeviceKind | None = None,
    urgent: bool = False,
    stale: bool = False,
    size: int | None = None,
) -> Image.Image:
    """Draw one minimal native-size tray icon: big digits + bottom state bar."""
    pixels = int(size) if size is not None else get_system_icon_size()
    pixels = max(16, min(128, pixels))
    img = Image.new("RGBA", (pixels, pixels), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    bar_h = max(2, int(round(pixels * BAR_HEIGHT_RATIO)))
    bar_margin = max(1, int(round(pixels * BAR_SIDE_MARGIN_RATIO)))
    bar_x0 = bar_margin
    bar_x1 = pixels - 1 - bar_margin
    bar_y0 = pixels - bar_h
    bar_y1 = pixels - 1
    bar_radius = max(1, bar_h // 2)

    draw.rounded_rectangle(
        (bar_x0, bar_y0, bar_x1, bar_y1),
        radius=bar_radius,
        fill=BAR_TRACK,
    )

    pct: int | None = max(0, min(100, int(percent))) if percent is not None else None
    text = tray_digit_text(pct)
    if pct is None:
        text_color = COLOR_TEXT_UNKNOWN
        bar_color: str | None = None
    else:
        low = urgent or pct <= LOW_BATTERY_LEVEL
        critical = pct <= CRITICAL_BATTERY_LEVEL
        if stale:
            text_color = COLOR_TEXT_UNKNOWN
            bar_color = BAR_STALE
        else:
            if critical:
                text_color = WARN_CRITICAL
            elif low:
                text_color = WARN_LOW
            else:
                text_color = COLOR_TEXT
            if charging is True:
                # Charging is shown by the bright-blue bar; digits still keep
                # their low-battery colour when the percentage is low.
                bar_color = BAR_CHARGING
            elif critical:
                bar_color = WARN_CRITICAL
            elif low:
                bar_color = WARN_LOW
            else:
                bar_color = DEVICE_BAR_COLORS.get(kind, OTHER_BAR)

    if bar_color is not None and pct is not None and pct > 0:
        full_width = bar_x1 - bar_x0 + 1
        fill_width = max(bar_h, int(round(full_width * pct / 100.0)))
        fill_width = min(fill_width, full_width)
        draw.rounded_rectangle(
            (bar_x0, bar_y0, bar_x0 + fill_width - 1, bar_y1),
            radius=bar_radius,
            fill=bar_color,
        )

    # Digits are the only foreground element and deliberately stop two native
    # pixels above the bar.  Fit the glyph ink, not the font's line box.
    max_width = max(6, pixels - 2 * TEXT_SIDE_MARGIN)
    available_height = max(8, pixels - bar_h - TEXT_BAR_GAP)
    target_height = min(
        available_height,
        max(8, int(round(pixels * TEXT_HEIGHT_RATIO))),
    )
    font, bbox = _fit_tray_text(
        draw,
        text,
        max_width=max_width,
        max_height=target_height,
        max_font_size=int(round(pixels * MAX_FONT_SCALE)),
    )
    glyph_w = bbox[2] - bbox[0]
    glyph_h = bbox[3] - bbox[1]
    x = (pixels - glyph_w) // 2 - bbox[0]
    text_bottom = pixels - bar_h - TEXT_BAR_GAP  # exclusive row below glyph
    y = text_bottom - glyph_h - bbox[1]
    draw.text((x, y), text, font=font, fill=text_color)

    return img


def make_app_icon(size: int = 256) -> Image.Image:
    """Static 256 px executable icon (the tray never uses this path)."""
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
    """README preview: honest nearest-neighbour zoom of the native 24 px icons."""
    native = 24
    states = [
        (
            "鼠标 85%",
            "蓝色状态条",
            make_icon(85, False, kind=DeviceKind.MOUSE, size=native),
        ),
        (
            "键盘 91%",
            "紫色状态条",
            make_icon(91, None, kind=DeviceKind.KEYBOARD, size=native),
        ),
        (
            "耳机 76%",
            "青色状态条",
            make_icon(76, None, kind=DeviceKind.HEADSET, size=native),
        ),
        (
            "手柄 88%",
            "橙色状态条",
            make_icon(88, False, kind=DeviceKind.GAMEPAD, size=native),
        ),
        (
            "手柄 15%",
            "琥珀黄：数字与条一起变色",
            make_icon(15, False, kind=DeviceKind.GAMEPAD, urgent=True, size=native),
        ),
        (
            "耳机 9%",
            "红色：数字与条一起告急",
            make_icon(9, None, kind=DeviceKind.HEADSET, urgent=True, size=native),
        ),
        (
            "鼠标 70%",
            "充电中：亮蓝条",
            make_icon(70, True, kind=DeviceKind.MOUSE, size=native),
        ),
        (
            "键盘 91%",
            "休眠：数字与条一起变灰",
            make_icon(91, None, kind=DeviceKind.KEYBOARD, stale=True, size=native),
        ),
        ("无读数", "灰色 -- / 空轨道", make_icon(None, None, size=native)),
    ]
    bg = "#1D2125"
    fg = "#E5E7EB"
    muted = "#9CA3AF"
    cell_w, cell_h = 196, 192
    preview = Image.new("RGB", (cell_w * len(states), cell_h), bg)
    d = ImageDraw.Draw(preview)
    label_font = _cjk_font(17, bold=True)
    sub_font = _cjk_font(12, bold=False)
    for i, (label, sublabel, icon) in enumerate(states):
        enlarged = icon.resize((96, 96), Image.Resampling.NEAREST)
        x = i * cell_w + (cell_w - enlarged.width) // 2
        y = 20
        preview.paste(enlarged, (x, y), enlarged)
        d.text((i * cell_w + cell_w / 2, 138), label, font=label_font, fill=fg, anchor="mm")
        d.text((i * cell_w + cell_w / 2, 162), sublabel, font=sub_font, fill=muted, anchor="mm")
    path.parent.mkdir(parents=True, exist_ok=True)
    preview.save(path, format="PNG")


class IconCache:
    """LRU cache of native-size tray images, keyed by rendered pixel size.

    The caller compares its key with the last applied key and only assigns
    ``icon.icon`` when it changes, so HICON creation happens on actual device /
    percentage / status changes rather than every timer tick.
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
        *,
        size: int | None = None,
    ) -> Image.Image:
        pixels = int(size) if size is not None else get_system_icon_size()
        key = (
            pixels,
            kind.value if kind else None,
            percent,
            charging,
            urgent,
            stale,
        )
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
                size=pixels,
            )
            self.builds += 1
            self._cache[key] = image
            self._cache.move_to_end(key)
            while len(self._cache) > self.maxsize:
                self._cache.popitem(last=False)
            return image
