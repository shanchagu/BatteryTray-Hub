"""Tray text shows keyboard battery, unknown charging state and sleep fallback."""

import unittest

from app.battery import ASLEEP_NOTE, MODEL_NAME, NO_DEVICE_NOTE
from app.main import TrayApp


def make_stub(**overrides):
    app = TrayApp.__new__(TrayApp)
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
    def test_success_with_unknown_charging(self):
        app = make_stub(
            channel="2.4G 接收器",
            current_percent=91,
            charging=None,
            last_known_percent=91,
        )
        self.assertEqual(app._menu_status(None), "键盘电量：91%（充电状态未知）")
        self.assertIn("2.4G 接收器", app._menu_substatus(None))
        self.assertIn(MODEL_NAME, app._menu_substatus(None))
        self.assertTrue(app._tooltip().startswith(MODEL_NAME + "："))
        self.assertIn("91%", app._tooltip())
        self.assertIn("充电状态未知", app._tooltip())

    def test_explicit_charging_states_still_render(self):
        app = make_stub(channel="2.4G 接收器", current_percent=70, charging=True)
        self.assertEqual(app._menu_status(None), "键盘电量：70%（充电中）")
        app.charging = False
        self.assertEqual(app._menu_status(None), "键盘电量：70%（未充电）")

    def test_asleep_keeps_last_reading_and_uses_dedicated_copy(self):
        app = make_stub(
            channel="2.4G 接收器",
            note=ASLEEP_NOTE,
            last_known_percent=91,
            last_known_charging=None,
        )
        self.assertEqual(app._menu_status(None), f"键盘电量：{ASLEEP_NOTE}")
        self.assertIn("上次 91%", app._menu_substatus(None))
        self.assertIn(ASLEEP_NOTE, app._tooltip())
        self.assertIn("上次 91%", app._tooltip())

    def test_no_device_message(self):
        app = make_stub(note=NO_DEVICE_NOTE, last_known_percent=91)
        self.assertEqual(app._menu_status(None), f"键盘电量：{NO_DEVICE_NOTE}")


if __name__ == "__main__":
    unittest.main()
