"""Native-pixel minimal icon rendering: big digits, state bar, cache and colour."""

import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from tray_hub.icons import (
    BAR_CHARGING,
    BAR_HEIGHT_RATIO,
    BAR_STALE,
    COLOR_TEXT,
    COLOR_TEXT_UNKNOWN,
    DEVICE_BAR_COLORS,
    IconCache,
    MAX_FONT_SCALE,
    TEXT_BAR_GAP,
    TEXT_HEIGHT_RATIO,
    TEXT_SIDE_MARGIN,
    WARN_CRITICAL,
    WARN_LOW,
    _fit_tray_text,
    get_system_icon_size,
    make_app_icon,
    make_icon,
    tray_digit_text,
)
from tray_hub.models import (
    CRITICAL_BATTERY_LEVEL,
    LOW_BATTERY_LEVEL,
    DeviceKind,
)


def rgb(hex_colour):
    return tuple(int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))


def rgb_set(image):
    return {pixel[:3] for pixel in image.get_flattened_data() if pixel[3] > 0}


def colours_in(image):
    return {pixel for pixel in image.get_flattened_data() if pixel[3] == 255}


def pixels_above_bar(icon, bar_top):
    width = icon.width
    return {
        icon.getpixel((x, y))[:3]
        for y in range(bar_top)
        for x in range(width)
        if icon.getpixel((x, y))[3] > 0
    }


def bar_colours(icon):
    bar_top = icon.height - max(2, int(round(icon.height * BAR_HEIGHT_RATIO)))
    return {
        icon.getpixel((x, y))[:3]
        for y in range(bar_top, icon.height)
        for x in range(icon.width)
        if icon.getpixel((x, y))[3] == 255
    }


def last_ink_row_above_bar(icon, bar_top):
    width = icon.width
    rows = []
    for y in range(bar_top):
        if any(icon.getpixel((x, y))[3] > 0 for x in range(width)):
            rows.append(y)
    return max(rows) if rows else None


class NativeSizeTests(unittest.TestCase):
    def test_system_icon_metric_is_sane(self):
        size = get_system_icon_size()
        self.assertIn(size, (16, 20, 24, 32, 36, 40, 48, 64))

    def test_size_defaults_to_system_metric_and_supports_explicit_sizes(self):
        with patch("tray_hub.icons.get_system_icon_size", return_value=24):
            default = make_icon(85, False, kind=DeviceKind.MOUSE)
        self.assertEqual(default.size, (24, 24))
        self.assertEqual(make_icon(85, False, size=32).size, (32, 32))
        self.assertEqual(make_icon(85, False, size=16).size, (16, 16))

    def test_all_states_render_at_native_sizes(self):
        states = [
            (None, None, None, False, False),
            (100, False, DeviceKind.MOUSE, False, False),
            (85, False, DeviceKind.KEYBOARD, False, False),
            (15, False, DeviceKind.GAMEPAD, True, False),
            (9, None, DeviceKind.HEADSET, True, False),
            (70, True, DeviceKind.MOUSE, False, False),
            (91, None, DeviceKind.KEYBOARD, False, True),
        ]
        for pixels in (16, 24, 32):
            for percent, charging, kind, urgent, stale in states:
                with self.subTest(pixels=pixels, percent=percent, kind=kind):
                    image = make_icon(
                        percent,
                        charging,
                        kind=kind,
                        urgent=urgent,
                        stale=stale,
                        size=pixels,
                    )
                    self.assertEqual(image.size, (pixels, pixels))
                    self.assertEqual(image.mode, "RGBA")

    def test_digits_fit_and_keep_side_margins(self):
        for pixels in (16, 24, 32):
            bar_h = max(2, int(round(pixels * BAR_HEIGHT_RATIO)))
            max_width = max(6, pixels - 2 * TEXT_SIDE_MARGIN)
            available_height = max(8, pixels - bar_h - TEXT_BAR_GAP)
            target_height = min(
                available_height,
                max(8, int(round(pixels * TEXT_HEIGHT_RATIO))),
            )
            draw = ImageDraw.Draw(Image.new("RGBA", (pixels, pixels)))
            for label in ("85", "9", "100"):
                with self.subTest(pixels=pixels, label=label):
                    _, bbox = _fit_tray_text(
                        draw,
                        label,
                        max_width=max_width,
                        max_height=target_height,
                        max_font_size=int(round(pixels * MAX_FONT_SCALE)),
                    )
                    glyph_width = bbox[2] - bbox[0]
                    glyph_height = bbox[3] - bbox[1]
                    self.assertLessEqual(glyph_width, max_width)
                    self.assertLessEqual(glyph_height, target_height)
                    # Total horizontal buffer outside the glyph: at least two
                    # native pixels (one on each side).
                    self.assertGreaterEqual(pixels - glyph_width, 2 * TEXT_SIDE_MARGIN)

    def test_digits_stop_exactly_two_pixels_above_the_bar(self):
        for pixels in (16, 24, 32):
            bar_h = max(2, int(round(pixels * BAR_HEIGHT_RATIO)))
            bar_top = pixels - bar_h
            for percent in (85, 9, 100):
                with self.subTest(pixels=pixels, percent=percent):
                    icon = make_icon(percent, False, kind=DeviceKind.MOUSE, size=pixels)
                    last_ink = last_ink_row_above_bar(icon, bar_top)
                    self.assertIsNotNone(last_ink)
                    gap = bar_top - (last_ink + 1)
                    self.assertEqual(gap, TEXT_BAR_GAP)

    def test_no_ring_or_badge_pixels_at_the_top(self):
        for pixels in (16, 24, 32):
            icon = make_icon(85, False, kind=DeviceKind.MOUSE, size=pixels)
            # The top row is transparent: nothing is sitting above the digits.
            self.assertTrue(all(icon.getpixel((x, 0))[3] == 0 for x in range(pixels)))

    def test_copy_is_native_not_a_resized_large_image(self):
        native_24 = make_icon(85, False, kind=DeviceKind.MOUSE, size=24)
        native_32 = make_icon(85, False, kind=DeviceKind.MOUSE, size=32)
        resized_32 = native_32.resize((24, 24), Image.Resampling.LANCZOS)
        self.assertNotEqual(native_24.tobytes(), resized_32.tobytes())

    def test_digit_label_has_no_leading_zero(self):
        self.assertEqual(tray_digit_text(None), "--")
        self.assertEqual(tray_digit_text(0), "0")
        self.assertEqual(tray_digit_text(9), "9")
        self.assertEqual(tray_digit_text(85), "85")
        self.assertEqual(tray_digit_text(100), "100")


class ColourTests(unittest.TestCase):
    def test_normal_bar_colour_identifies_device(self):
        self.assertEqual(LOW_BATTERY_LEVEL, 15)
        self.assertEqual(CRITICAL_BATTERY_LEVEL, 10)
        for kind, colour in DEVICE_BAR_COLORS.items():
            with self.subTest(kind=kind):
                icon = make_icon(100, False, kind=kind, size=24)
                self.assertIn(rgb(colour), bar_colours(icon))
                self.assertIn(rgb(colour) + (255,), colours_in(icon))

    def test_unknown_kind_uses_neutral_bar(self):
        mouse = make_icon(100, False, kind=DeviceKind.MOUSE, size=24)
        other = make_icon(100, False, kind=None, size=24)
        self.assertIn(rgb(DEVICE_BAR_COLORS[DeviceKind.OTHER]), bar_colours(other))
        self.assertTrue(bar_colours(mouse).isdisjoint(bar_colours(other)))

    def test_low_battery_colours_digits_and_bar_together_amber(self):
        icon = make_icon(15, False, kind=DeviceKind.GAMEPAD, urgent=True, size=24)
        bar_top = icon.height - max(2, int(round(24 * BAR_HEIGHT_RATIO)))
        self.assertIn(rgb(WARN_LOW), bar_colours(icon))
        self.assertIn(rgb(WARN_LOW), pixels_above_bar(icon, bar_top))
        self.assertNotIn(rgb(DEVICE_BAR_COLORS[DeviceKind.GAMEPAD]), rgb_set(icon))

    def test_critical_battery_colours_digits_and_bar_together_red(self):
        icon = make_icon(9, None, kind=DeviceKind.HEADSET, urgent=True, size=24)
        bar_top = icon.height - max(2, int(round(24 * BAR_HEIGHT_RATIO)))
        self.assertIn(rgb(WARN_CRITICAL), bar_colours(icon))
        self.assertIn(rgb(WARN_CRITICAL), pixels_above_bar(icon, bar_top))
        self.assertNotIn(rgb(DEVICE_BAR_COLORS[DeviceKind.HEADSET]), rgb_set(icon))

    def test_low_thresholds_are_inclusive(self):
        # 15 % is the last amber warning; 16 % is normal device colour.
        amber = make_icon(15, False, kind=DeviceKind.MOUSE, size=24)
        normal = make_icon(16, False, kind=DeviceKind.MOUSE, size=24)
        self.assertIn(rgb(WARN_LOW), bar_colours(amber))
        self.assertIn(rgb(DEVICE_BAR_COLORS[DeviceKind.MOUSE]), bar_colours(normal))
        red = make_icon(10, False, kind=DeviceKind.MOUSE, size=24)
        self.assertIn(rgb(WARN_CRITICAL), bar_colours(red))

    def test_charging_turns_bar_bright_blue(self):
        icon = make_icon(70, True, kind=DeviceKind.MOUSE, size=24)
        bar_top = icon.height - max(2, int(round(24 * BAR_HEIGHT_RATIO)))
        self.assertIn(rgb(BAR_CHARGING), bar_colours(icon))
        self.assertIn(rgb(COLOR_TEXT), pixels_above_bar(icon, bar_top))
        self.assertNotIn(rgb(DEVICE_BAR_COLORS[DeviceKind.MOUSE]), rgb_set(icon))

    def test_charging_at_low_battery_keeps_warning_digits_but_blue_bar(self):
        icon = make_icon(9, True, kind=DeviceKind.HEADSET, size=24)
        bar_top = icon.height - max(2, int(round(24 * BAR_HEIGHT_RATIO)))
        self.assertIn(rgb(BAR_CHARGING), bar_colours(icon))
        self.assertIn(rgb(WARN_CRITICAL), pixels_above_bar(icon, bar_top))

    def test_stale_reading_uses_grey_digits_and_bar(self):
        icon = make_icon(91, None, kind=DeviceKind.KEYBOARD, stale=True, size=24)
        bar_top = icon.height - max(2, int(round(24 * BAR_HEIGHT_RATIO)))
        self.assertIn(rgb(BAR_STALE), bar_colours(icon))
        self.assertIn(rgb(COLOR_TEXT_UNKNOWN), pixels_above_bar(icon, bar_top))
        self.assertNotIn(rgb(DEVICE_BAR_COLORS[DeviceKind.KEYBOARD]), rgb_set(icon))

    def test_no_reading_has_grey_dashes_and_empty_track(self):
        icon = make_icon(None, None, kind=DeviceKind.MOUSE, size=24)
        bar_top = icon.height - max(2, int(round(24 * BAR_HEIGHT_RATIO)))
        self.assertIn(rgb(COLOR_TEXT_UNKNOWN), pixels_above_bar(icon, bar_top))
        # Only the translucent track is present; no opaque bar fill.
        bar_pixels = {
            icon.getpixel((x, y))
            for y in range(bar_top, icon.height)
            for x in range(icon.width)
            if icon.getpixel((x, y))[3] > 0
        }
        self.assertTrue(bar_pixels)
        self.assertTrue(all(pixel[3] < 255 for pixel in bar_pixels))

    def test_five_percent_shows_red_warning_with_minimum_fill(self):
        icon = make_icon(5, False, kind=DeviceKind.HEADSET, urgent=True, size=24)
        self.assertIn(rgb(WARN_CRITICAL), bar_colours(icon))

    def test_100_percent_fits_three_digits_without_clipping(self):
        icon = make_icon(100, False, kind=DeviceKind.MOUSE, size=24)
        self.assertEqual(icon.size, (24, 24))
        self.assertNotEqual(
            icon.tobytes(),
            make_icon(None, None, kind=DeviceKind.MOUSE, size=24).tobytes(),
        )
        white_pixels = [
            (x, y)
            for y in range(icon.height)
            for x in range(icon.width)
            if icon.getpixel((x, y))[:3] == rgb(COLOR_TEXT)
            and icon.getpixel((x, y))[3] == 255
        ]
        self.assertTrue(white_pixels)


class CacheTests(unittest.TestCase):
    def test_cache_returns_same_object_for_same_state_and_size(self):
        cache = IconCache()
        first = cache.get(85, False, DeviceKind.MOUSE, False, False, size=24)
        second = cache.get(85, False, DeviceKind.MOUSE, False, False, size=24)
        self.assertIs(first, second)
        self.assertEqual(cache.builds, 1)
        self.assertEqual(cache.hits, 1)
        other = cache.get(85, False, DeviceKind.KEYBOARD, False, False, size=24)
        self.assertIsNot(first, other)
        self.assertEqual(cache.builds, 2)

    def test_cache_key_includes_native_pixel_size(self):
        cache = IconCache()
        small = cache.get(85, False, DeviceKind.MOUSE, False, False, size=24)
        large = cache.get(85, False, DeviceKind.MOUSE, False, False, size=32)
        self.assertIsNot(small, large)
        self.assertEqual(small.size, (24, 24))
        self.assertEqual(large.size, (32, 32))
        self.assertEqual(cache.builds, 2)

    def test_cache_default_uses_system_metric(self):
        cache = IconCache()
        with patch("tray_hub.icons.get_system_icon_size", return_value=24):
            image = cache.get(85, False, DeviceKind.MOUSE, False, False)
        self.assertEqual(image.size, (24, 24))

    def test_cache_distinguishes_every_visual_state(self):
        cache = IconCache()
        images = [
            cache.get(85, False, DeviceKind.MOUSE, False, False, size=24),
            cache.get(85, None, DeviceKind.MOUSE, False, False, size=24),
            cache.get(85, True, DeviceKind.MOUSE, False, False, size=24),
            cache.get(85, False, DeviceKind.MOUSE, True, False, size=24),
            cache.get(85, False, DeviceKind.MOUSE, False, True, size=24),
            cache.get(85, False, DeviceKind.KEYBOARD, False, False, size=24),
            cache.get(None, None, None, False, False, size=24),
        ]
        self.assertEqual(cache.builds, len(images))
        self.assertEqual(len({id(image) for image in images}), len(images))

    def test_lru_evicts_old_entries_but_keeps_recent(self):
        cache = IconCache(maxsize=2)
        one = cache.get(85, False, DeviceKind.MOUSE, False, False, size=24)
        two = cache.get(80, False, DeviceKind.KEYBOARD, False, False, size=24)
        cache.get(85, False, DeviceKind.MOUSE, False, False, size=24)
        three = cache.get(15, True, DeviceKind.GAMEPAD, True, False, size=24)
        self.assertEqual(cache.builds, 3)
        self.assertEqual(len(cache._cache), 2)
        self.assertIs(cache.get(85, False, DeviceKind.MOUSE, False, False, size=24), one)
        self.assertIsNot(cache.get(80, False, DeviceKind.KEYBOARD, False, False, size=24), two)
        self.assertIsNot(three, one)

    def test_static_app_icon(self):
        image = make_app_icon()
        self.assertEqual(image.size, (256, 256))
        self.assertEqual(image.mode, "RGBA")
        self.assertEqual(image.getpixel((20, 128))[:3], (29, 78, 216))


if __name__ == "__main__":
    unittest.main()
