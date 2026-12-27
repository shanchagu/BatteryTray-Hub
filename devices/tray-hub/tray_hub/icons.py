"""Native-pixel tray icons, drawn directly at the Windows small-icon size.

There is deliberately no supersampling/downsampling step for tray icons: the
pixel grid comes from ``GetSystemMetrics(SM_CXSMICON)`` (24 px at 150 % DPI on
this machine) and every shape/text position is integer aligned.  Only the
static 256 px executable icon and the README preview use other sizes.

Visual language
---------------
* Device identity is the **filled background colour** of the inner disc:
  blue mouse, purple keyboard, teal headset, orange gamepad.
* Battery state is the **outer progress ring**: a dark track plus a
  device-coloured arc normally, amber/red for low/critical, bright blue while
  charging and grey while a reading is stale.
* The centre holds only the percentage digits, zero-padded to two digits
  (``09``) so every device gets the same large bold glyph size.  ``100`` keeps
  all three digits and shrinks just enough to fit.
"""

from __future__ import annotations

import ctypes
import os
import threading
from collections import OrderedDict
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .models import DeviceKind

DEFAULT_ICON_SIZE = 24
SM_CXSMICON = 49
SM_CYSMICON = 50

COLOR_TEXT = "#FFFFFF"
COLOR_TEXT_UNKNOWN = "#E5E7EB"

# device -> (inner disc fill, normal progress-ring colour)
DEVICE_COLORS: dict[DeviceKind, tuple[str, str]] = {
    DeviceKind.MOUSE: ("#1D4ED8", "#60A5FA"),
    DeviceKind.KEYBOARD: ("#6D28D9", "#C084FC"),
    DeviceKind.HEADSET: ("#0F766E", "#2DD4BF"),
    DeviceKind.GAMEPAD: ("#C2410C", "#FB923C"),
    DeviceKind.OTHER: ("#334155", "#94A3B8"),
}
OTHER_TILE = "#334155"
RING_TRACK = (15, 23, 42, 215)

RING_LOW = "#F59E0B"
RING_LOW_PROGRESS = "#FDE68A"
RING_CRITICAL = "#EF4444"
RING_CRITICAL_PROGRESS = "#FCA5A5"
RING_CHARGING = "#38BDF8"
RING_CHARGING_PROGRESS = "#BAE6FD"
RING_STALE = "#6B7280"
RING_STALE_PROGRESS = "#D1D5DB"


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
    """Tiny-size font: Bahnschrift Bold Condensed (DIN-like), then Segoe UI Bold.

    Bahnschrift is shipped with Windows 10 1709+ / Windows 11 and exposes
    variable weight/width axes.  Its condensed bold cut keeps two digits wide
    enough yet lets them fill the vertical space at 16-32 px.  A system without
    it falls back to Segoe UI Bold, then Arial Bold, then Pillow's default.
    """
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


def make_icon(
    percent: int | None,
    charging: bool | None = None,
    *,
    kind: DeviceKind | None = None,
    urgent: bool = False,
    stale: bool = False,
    size: int | None = None,
) -> Image.Image:
    """Draw one tray icon directly on the real small-icon pixel grid."""
    pixels = int(size) if size is not None else get_system_icon_size()
    pixels = max(16, min(128, pixels))
    img = Image.new("RGBA", (pixels, pixels), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    ring_width = max(1, int(round(pixels * 0.085)))
    outer_box = (0, 0, pixels - 1, pixels - 1)
    disc_box = (ring_width, ring_width, pixels - 1 - ring_width, pixels - 1 - ring_width)
    tile_color = DEVICE_COLORS.get(kind, (OTHER_TILE, "#94A3B8"))[0]
    device_ring = DEVICE_COLORS.get(kind, (OTHER_TILE, "#94A3B8"))[1]

    pct: int | None
    if percent is None:
        pct = None
        text = "--"
        text_color = COLOR_TEXT_UNKNOWN
    else:
        pct = max(0, min(100, int(percent)))
        # Two digits keep the same bold size for every single/double-digit
        # battery level; 100 % is the only three-digit exception.
        text = f"{pct:02d}" if pct < 100 else "100"
        text_color = COLOR_TEXT

    # Outer ring: device-coloured progress arc by default; warning states fill
    # the whole ring so even 9 % is visibly red at tray size.
    full_ring: str | None = None
    progress_color = device_ring
    if stale:
        full_ring = RING_STALE
        progress_color = RING_STALE_PROGRESS
    elif pct is not None and charging is True:
        full_ring = RING_CHARGING
        progress_color = RING_CHARGING_PROGRESS
    elif pct is not None and pct <= 10:
        full_ring = RING_CRITICAL
        progress_color = RING_CRITICAL_PROGRESS
    elif pct is not None and (urgent or pct <= 20):
        full_ring = RING_LOW
        progress_color = RING_LOW_PROGRESS

    if full_ring is None:
        draw.ellipse(outer_box, outline=RING_TRACK, width=ring_width)
    else:
        draw.ellipse(outer_box, outline=full_ring, width=ring_width)

    if pct is not None and pct > 0:
        if pct >= 100:
            draw.ellipse(outer_box, outline=progress_color, width=ring_width)
        else:
            draw.arc(
                outer_box,
                start=-90,
                end=-90 + (360 * pct / 100.0),
                fill=progress_color,
                width=ring_width,
            )

    # Device-coloured background disc (integer inset = ring width).
    draw.ellipse(disc_box, fill=tile_color)

    # Digits are the only foreground element.  Fit the glyph ink, not the
    # font's line box, to the inner disc and target ~70 % icon height.
    inner_width = pixels - 2 * ring_width
    max_width = max(6, inner_width - 1)
    target_height = max(8, int(round(pixels * 0.70)))
    font, bbox = _fit_tray_text(
        draw,
        text,
        max_width=max_width,
        max_height=target_height,
        max_font_size=pixels,
    )
    glyph_w = bbox[2] - bbox[0]
    glyph_h = bbox[3] - bbox[1]
    x = (pixels - glyph_w) // 2 - bbox[0]
    y = (pixels - glyph_h) // 2 - bbox[1]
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
        ("鼠标 85%", "蓝色背景 · 2.4G", make_icon(85, False, kind=DeviceKind.MOUSE, size=native)),
        (
            "键盘 91%",
            "紫色背景 · 休眠灰环",
            make_icon(91, None, kind=DeviceKind.KEYBOARD, stale=True, size=native),
        ),
        (
            "手柄 15%",
            "橙色背景 · 低电琥珀环",
            make_icon(15, False, kind=DeviceKind.GAMEPAD, urgent=True, size=native),
        ),
        (
            "耳机 9%",
            "青色背景 · 告急红环常驻",
            make_icon(9, None, kind=DeviceKind.HEADSET, urgent=True, size=native),
        ),
        (
            "鼠标 70%",
            "蓝色背景 · 充电亮蓝环",
            make_icon(70, True, kind=DeviceKind.MOUSE, size=native),
        ),
        ("无读数", "离线 / 暂无设备", make_icon(None, None, kind=None, stale=True, size=native)),
    ]
    bg = "#1D2125"
    fg = "#E5E7EB"
    muted = "#9CA3AF"
    cell_w, cell_h = 208, 192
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
    percentage / status changes rather than every timer tick or empty rotation.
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
