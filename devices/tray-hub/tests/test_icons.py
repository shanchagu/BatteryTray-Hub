"""Icon rendering/caching; the tray must only rebuild changed images."""

import unittest

from tray_hub.icons import IconCache, make_app_icon, make_icon
from tray_hub.models import DeviceKind


class IconTests(unittest.TestCase):
    def test_all_states_render_as_64px_rgba(self):
        states = [
            (None, None, None, False, False),
            (100, False, DeviceKind.MOUSE, False, False),
            (85, False, DeviceKind.KEYBOARD, False, False),
            (15, False, DeviceKind.GAMEPAD, True, False),
            (9, None, DeviceKind.HEADSET, True, False),
            (70, True, DeviceKind.MOUSE, False, False),
            (91, None, DeviceKind.KEYBOARD, False, True),
        ]
        for percent, charging, kind, urgent, stale in states:
            with self.subTest(percent=percent, kind=kind):
                image = make_icon(
                    percent,
                    charging,
                    kind=kind,
                    urgent=urgent,
                    stale=stale,
                )
                self.assertEqual(image.size, (64, 64))
                self.assertEqual(image.mode, "RGBA")

    def test_cache_returns_same_object_for_same_state(self):
        cache = IconCache()
        first = cache.get(85, False, DeviceKind.MOUSE, False, False)
        second = cache.get(85, False, DeviceKind.MOUSE, False, False)
        self.assertIs(first, second)
        self.assertEqual(cache.builds, 1)
        self.assertEqual(cache.hits, 1)
        other = cache.get(85, False, DeviceKind.KEYBOARD, False, False)
        self.assertIsNot(first, other)
        self.assertEqual(cache.builds, 2)

    def test_cache_distinguishes_every_visual_state(self):
        cache = IconCache()
        images = [
            cache.get(85, False, DeviceKind.MOUSE, False, False),
            cache.get(85, None, DeviceKind.MOUSE, False, False),
            cache.get(85, True, DeviceKind.MOUSE, False, False),
            cache.get(85, False, DeviceKind.MOUSE, True, False),
            cache.get(85, False, DeviceKind.MOUSE, False, True),
            cache.get(85, False, DeviceKind.KEYBOARD, False, False),
            cache.get(None, None, None, False, False),
        ]
        self.assertEqual(cache.builds, len(images))
        self.assertEqual(len({id(image) for image in images}), len(images))

    def test_lru_evicts_old_entries_but_keeps_recent(self):
        cache = IconCache(maxsize=2)
        one = cache.get(85, False, DeviceKind.MOUSE, False, False)
        two = cache.get(80, False, DeviceKind.KEYBOARD, False, False)
        cache.get(85, False, DeviceKind.MOUSE, False, False)  # refresh one
        three = cache.get(15, True, DeviceKind.GAMEPAD, True, False)
        self.assertEqual(cache.builds, 3)
        self.assertEqual(len(cache._cache), 2)
        self.assertIs(cache.get(85, False, DeviceKind.MOUSE, False, False), one)
        self.assertIsNot(cache.get(80, False, DeviceKind.KEYBOARD, False, False), two)
        self.assertIsNot(three, one)

    def test_static_app_icon(self):
        image = make_app_icon()
        self.assertEqual(image.size, (256, 256))
        self.assertEqual(image.mode, "RGBA")
        self.assertEqual(image.getpixel((20, 128))[:3], (29, 78, 216))

    def test_low_and_stale_icons_are_visually_distinct(self):
        low_mouse = make_icon(15, False, kind=DeviceKind.MOUSE, urgent=True)
        sleeping_keyboard = make_icon(15, False, kind=DeviceKind.KEYBOARD, stale=True)
        self.assertNotEqual(low_mouse.tobytes(), sleeping_keyboard.tobytes())
        with_bar = make_icon(85, False, kind=DeviceKind.MOUSE)
        without_bar = make_icon(None, None, kind=DeviceKind.MOUSE)
        self.assertNotEqual(with_bar.tobytes(), without_bar.tobytes())


if __name__ == "__main__":
    unittest.main()
