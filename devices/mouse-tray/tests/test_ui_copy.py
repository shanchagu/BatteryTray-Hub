"""Tray text distinguishes the receiver, wired, and wired-fallback states."""

import unittest

from app.battery import NO_DEVICE_NOTE, WIRED_FALLBACK_NOTE
from app.main import TrayApp


def make_stub(**overrides):
    app = TrayApp.__new__(TrayApp)
    app.model_id = 1
    app.channel = ""
    app.current_percent = None
    app.charging = None
    app.note = ""
    app.last_known_percent = None
    app.last_known_charging = None
    app.last_ok_epoch = 1798360000.0
    for key, value in overrides.items():
        setattr(app, key, value)
    return app


class CopyTests(unittest.TestCase):
    def test_wired_success_shows_channel_and_charging(self):
        app = make_stub(
            channel="USB 有线",
            current_percent=95,
            charging=True,
            last_known_percent=95,
        )
        self.assertEqual(app._menu_status(None), "鼠标电量：95%（充电中）")
        self.assertIn("USB 有线", app._menu_substatus(None))
        self.assertIn("USB 有线", app._tooltip())
        self.assertIn("充电中", app._tooltip())

    def test_receiver_success_keeps_the_2g_label(self):
        app = make_stub(
            channel="2.4G 接收器",
            current_percent=65,
            charging=False,
            last_known_percent=65,
        )
        self.assertEqual(app._menu_status(None), "鼠标电量：65%（未充电）")
        self.assertIn("2.4G 接收器", app._menu_substatus(None))
        self.assertIn("2.4G 接收器", app._tooltip())
        self.assertNotIn("USB 有线", app._tooltip())

    def test_wired_fallback_keeps_last_reading_and_uses_dedicated_copy(self):
        app = make_stub(
            channel="USB 有线",
            note=WIRED_FALLBACK_NOTE,
            last_known_percent=65,
            last_known_charging=False,
        )
        self.assertEqual(app._menu_status(None), WIRED_FALLBACK_NOTE)
        self.assertIn("USB 有线", app._menu_substatus(None))
        self.assertIn("上次 65%", app._menu_substatus(None))
        self.assertTrue(app._tooltip().startswith("双飞燕 RM65 Ultra 轻量化："))
        self.assertIn(WIRED_FALLBACK_NOTE, app._tooltip())
        self.assertIn("上次 65%", app._tooltip())

    def test_no_device_does_not_reuse_the_old_receiver_only_message(self):
        app = make_stub(note=NO_DEVICE_NOTE, last_known_percent=65)
        self.assertEqual(app._menu_status(None), f"鼠标电量：{NO_DEVICE_NOTE}")
        self.assertNotEqual(app._menu_status(None), "鼠标电量：未找到接收器")


if __name__ == "__main__":
    unittest.main()
