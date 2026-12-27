"""Native-pixel icon rendering, colour channels and cache behaviour."""

import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from tray_hub.icons import (
    DEVICE_COLORS,
    IconCache,
    RING_CHARGING,
    RING_CRITICAL,
    RING_LOW,
    RING_STALE,
    _fit_tray_text,
    get_system_icon_size,
    make_app_icon,
    make_icon,
)
from tray_hub.models import DeviceKind


def colors_in(image):
    pixels = (
        image.get_flattened_data()
        if hasattr(image, "get_flattened_data")
        else image.getdata()
    )
    return {
        (r, g, b, a)
        for (r, g, b, a) in pixels
        if a == 255
    }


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

    def test_digits_fill_about_seventy_percent_of_height(self):
        for pixels in (16, 24, 32):
            ring_width = max(1, int(round(pixels * 0.085)))
            max_width = max(6, pixels - 2 * ring_width - 1)
            target_height = max(8, int(round(pixels * 0.70)))
            draw = ImageDraw.Draw(Image.new("RGBA", (pixels, pixels)))
            _, bbox = _fit_tray_text(
                draw,
                "88",
                max_width=max_width,
                max_height=target_height,
                max_font_size=pixels,
            )
            glyph_width = bbox[2] - bbox[0]
            glyph_height = bbox[3] - bbox[1]
            self.assertLessEqual(glyph_width, max_width)
            self.assertLessEqual(glyph_height, target_height)
            self.assertGreaterEqual(glyph_height, int(target_height * 0.85))

    def test_copy_is_native_not_a_resized_large_image(self):
        # A 24 px render and a 32 px render are independently rasterised, so a
        # plain downscale of the 32 px glyphs cannot reproduce the 24 px one.
        native_24 = make_icon(85, False, kind=DeviceKind.MOUSE, size=24)
        native_32 = make_icon(85, False, kind=DeviceKind.MOUSE, size=32)
        resized_32 = native_32.resize((24, 24), Image.Resampling.LANCZOS)
        self.assertNotEqual(native_24.tobytes(), resized_32.tobytes())


class ColourChannelTests(unittest.TestCase):
    def test_background_disc_colour_identifies_each_device_kind(self):
        self.assertEqual(len(set(DEVICE_COLORS.values())), len(DeviceKind))
        for kind in (
            DeviceKind.MOUSE,
            DeviceKind.KEYBOARD,
            DeviceKind.HEADSET,
            DeviceKind.GAMEPAD,
            DeviceKind.OTHER,
        ):
            with self.subTest(kind=kind):
                image = make_icon(None, None, kind=kind, size=24)
                expected = tuple(int(DEVICE_COLORS[kind][0][i : i + 2], 16) for i in (1, 3, 5))
                self.assertEqual(image.getpixel((12, 4))[:3], expected)
                self.assertEqual(image.getpixel((12, 4))[3], 255)

    def test_mouse_keyboard_headset_backgrounds_are_visually_distinct(self):
        mouse = make_icon(None, None, kind=DeviceKind.MOUSE, size=24)
        keyboard = make_icon(None, None, kind=DeviceKind.KEYBOARD, size=24)
        headset = make_icon(None, None, kind=DeviceKind.HEADSET, size=24)
        self.assertNotEqual(mouse.tobytes(), keyboard.tobytes())
        self.assertNotEqual(keyboard.tobytes(), headset.tobytes())
        self.assertNotEqual(mouse.tobytes(), headset.tobytes())

    def test_ring_colour_encodes_battery_state(self):
        def rgb(hex_colour):
            return tuple(int(hex_colour[i : i + 2], 16) for i in (1, 3, 5)) + (255,)

        healthy = colors_in(make_icon(85, False, kind=DeviceKind.MOUSE, size=24))
        low = colors_in(make_icon(15, False, kind=DeviceKind.MOUSE, urgent=True, size=24))
        critical = colors_in(make_icon(9, None, kind=DeviceKind.HEADSET, urgent=True, size=24))
        charging = colors_in(make_icon(70, True, kind=DeviceKind.MOUSE, size=24))
        stale = colors_in(make_icon(91, None, kind=DeviceKind.KEYBOARD, stale=True, size=24))

        self.assertIn(rgb(DEVICE_COLORS[DeviceKind.MOUSE][1]), healthy)
        self.assertIn(rgb(RING_LOW), low)
        self.assertIn(rgb(RING_CRITICAL), critical)
        self.assertIn(rgb(RING_CHARGING), charging)
        self.assertIn(rgb(RING_STALE), stale)

    def test_critical_icon_keeps_device_background_but_turns_ring_red(self):
        critical = make_icon(9, None, kind=DeviceKind.HEADSET, urgent=True, size=24)
        expected_tile = tuple(
            int(DEVICE_COLORS[DeviceKind.HEADSET][0][i : i + 2], 16) for i in (1, 3, 5)
        )
        self.assertIn(expected_tile + (255,), colors_in(critical))
        red = (int(RING_CRITICAL[1:3], 16), int(RING_CRITICAL[3:5], 16), int(RING_CRITICAL[5:7], 16), 255)
        self.assertIn(red, colors_in(critical))

    def test_charging_ring_is_not_the_amber_or_red_warning(self):
        charging = colors_in(make_icon(9, True, kind=DeviceKind.HEADSET, urgent=True, size=24))
        self.assertIn(
            (int(RING_CHARGING[1:3], 16), int(RING_CHARGING[3:5], 16), int(RING_CHARGING[5:7], 16), 255),
            charging,
        )
        self.assertNotIn(
            (int(RING_CRITICAL[1:3], 16), int(RING_CRITICAL[3:5], 16), int(RING_CRITICAL[5:7], 16), 255),
            charging,
        )

    def test_five_percent_does_not_zero_pad_away_the_warning(self):
        single = make_icon(5, False, kind=DeviceKind.HEADSET, urgent=True, size=24)
        self.assertEqual(single.getpixel((12, 1))[3], 255)
        red = (int(RING_CRITICAL[1:3], 16), int(RING_CRITICAL[3:5], 16), int(RING_CRITICAL[5:7], 16), 255)
        self.assertIn(red, colors_in(single))

    def test_100_percent_fits_three_digits_without_clipping(self):
        icon = make_icon(100, False, kind=DeviceKind.MOUSE, size=24)
        self.assertEqual(icon.size, (24, 24))
        # The renderer must not fall back to drawing "--".
        self.assertNotEqual(icon.tobytes(), make_icon(None, None, kind=DeviceKind.MOUSE, size=24).tobytes())
        white_pixels = [
            (x, y)
            for y in range(24)
            for x in range(24)
            if icon.getpixel((x, y))[:3] == (255, 255, 255)
            and icon.getpixel((x, y))[3] == 255
        ]
        self.assertTrue(white_pixels)
        self.assertTrue(all(2 <= x <= 21 for x, _ in white_pixels))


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
