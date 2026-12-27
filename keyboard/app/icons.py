"""Tray icon rendering (large bold white digits + 2px bottom battery bar)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

SIZE = 64

COLOR_TEXT = "#FFFFFF"
COLOR_TEXT_UNKNOWN = "#9CA3AF"

BAR_OK = "#22C55E"
BAR_LOW = "#FBBF24"
BAR_CRITICAL = "#EF4444"
BAR_CHARGING = "#3B82F6"
BAR_TRACK = (255, 255, 255, 55)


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


def _fit_font(draw: ImageDraw.ImageDraw, text: str, max_width: float, start_px: int, min_px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    size = start_px
    font = _font(size, bold=False)
    while size > min_px and draw.textlength(text, font=font) > max_width:
        size -= 1
        font = _font(size, bold=False)
    return font


def make_icon(percent: int | None, charging: bool | None = False) -> Image.Image:
    """Render a transparent 64px RGBA tray image: large bold digits + thin bottom bar."""
    ss = 3
    canvas_size = SIZE * ss
    img = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Bottom 2px bar (scaled from 24px physical tray slot -> ~5.5px on 64px canvas).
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
        text_color = COLOR_TEXT
        if charging:
            bar_color = BAR_CHARGING
        elif pct <= 10:
            bar_color = BAR_CRITICAL
        elif pct <= 15:
            bar_color = BAR_LOW
        else:
            bar_color = BAR_OK
        start_size = 64 if len(text) <= 2 else 46

    # Fit bold digits to fill the full icon width above the bottom bar.
    size = start_size * ss
    font = _font(size, bold=True)
    while size > 24 * ss and draw.textlength(text, font=font) > (SIZE - 1) * ss:
        size -= 1
        font = _font(size, bold=True)

    # Center digits vertically in the space above the bar (with a slight visual
    # downward nudge so the baseline sits crisply above the bar).
    draw.text(
        (canvas_size / 2, (bar_y0 - 3 * ss) / 2),
        text,
        font=font,
        fill=text_color,
        anchor="mm",
    )

    # Draw subtle track and colored fill bar at the bottom.
    draw.rounded_rectangle((bar_x0, bar_y0, bar_x1, bar_y1 - 1), radius=bar_r, fill=BAR_TRACK)
    if bar_color is not None and pct > 0:
        min_fill_w = bar_h
        full_w = bar_x1 - bar_x0
        fill_w = max(min_fill_w, int(round(full_w * pct / 100.0)))
        draw.rounded_rectangle((bar_x0, bar_y0, bar_x0 + fill_w, bar_y1 - 1), radius=bar_r, fill=bar_color)

    return _premultiplied_downsample(img, (SIZE, SIZE))


def make_app_icon(size: int = 256) -> Image.Image:
    """Static keyboard pictogram used for the executable / shortcut."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    s = size / 256.0
    draw.rounded_rectangle(
        (int(10 * s), int(10 * s), int(246 * s), int(246 * s)),
        radius=int(56 * s),
        fill="#1D4ED8",
    )
    # White keyboard body.
    draw.rounded_rectangle(
        (int(34 * s), int(70 * s), int(222 * s), int(190 * s)),
        radius=int(20 * s),
        fill="white",
    )
    key = "#1D4ED8"
    for row, y0 in enumerate((88, 116, 144)):
        if row < 2:
            for col in range(7):
                x0 = 50 + col * 24
                draw.rounded_rectangle(
                    (int(x0 * s), int(y0 * s), int((x0 + 18) * s), int((y0 + 18) * s)),
                    radius=int(4 * s),
                    fill=key,
                )
        else:
            for x0 in (50, 74, 98, 122):
                draw.rounded_rectangle(
                    (int(x0 * s), int(y0 * s), int((x0 + 18) * s), int((y0 + 18) * s)),
                    radius=int(4 * s),
                    fill=key,
                )
            # Space bar.
            draw.rounded_rectangle(
                (int(146 * s), int(y0 * s), int(208 * s), int((y0 + 18) * s)),
                radius=int(4 * s),
                fill=key,
            )
    return img


def save_app_ico(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = make_app_icon(256)
    image.save(path, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def save_preview(path: Path) -> None:
    """A README preview showing the tray states at a legible zoom."""
    states = [
        ("70%", make_icon(70, False)),
        ("15%", make_icon(15, False)),
        ("9%", make_icon(9, False)),
        ("charging", make_icon(70, True)),
        ("asleep", make_icon(None)),
        ("100%", make_icon(100, False)),
    ]
    bg = "#1D2125"
    fg = "#E5E7EB"
    cell_w, cell_h = 180, 170
    preview = Image.new("RGB", (cell_w * len(states), cell_h), bg)
    d = ImageDraw.Draw(preview)
    label_font = _font(16, bold=False)
    for i, (label, icon) in enumerate(states):
        x = i * cell_w + (cell_w - icon.width) // 2
        y = 32
        preview.paste(icon, (x, y), icon)
        d.text((i * cell_w + cell_w / 2, 136), label, font=label_font, fill=fg, anchor="mm")
    path.parent.mkdir(parents=True, exist_ok=True)
    preview.save(path, format="PNG")
