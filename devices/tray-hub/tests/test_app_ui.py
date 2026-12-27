"""The worker's UI sync must not reassign the tray icon on unchanged ticks."""

import logging
import threading
import unittest

from providers.base import ProviderInfo
from tray_hub.app import TrayApp
from tray_hub.hub import DeviceHub
from tray_hub.icons import IconCache
from tray_hub.menu import menu_signature
from tray_hub.models import DeviceKind, DeviceObservation
from tray_hub.state import Config


class FakeIcon:
    def __init__(self):
        self.image_assignments = 0
        self.titles = []
        self.menu_assignments = 0
        self._image = None
        self._title = None
        self._menu = None

    @property
    def icon(self):
        return self._image

    @icon.setter
    def icon(self, image):
        self.image_assignments += 1
        self._image = image

    @property
    def title(self):
        return self._title

    @title.setter
    def title(self, value):
        self.titles.append(value)
        self._title = value

    @property
    def menu(self):
        return self._menu

    @menu.setter
    def menu(self, value):
        self.menu_assignments += 1
        self._menu = value


class FakeProvider:
    id = "fake"
    info = ProviderInfo("fake", "测试采集器")

    def __init__(self):
        self.observations = [
            DeviceObservation(
                "fake:mouse",
                "测试鼠标",
                DeviceKind.MOUSE,
                85,
                False,
                "2.4G 接收器",
                True,
            ),
            DeviceObservation(
                "fake:keyboard",
                "测试键盘",
                DeviceKind.KEYBOARD,
                80,
                None,
                "2.4G 接收器",
                True,
            ),
        ]

    def poll(self, now):
        return list(self.observations)

    def topology_signature(self):
        return (("fake",),)


def make_stub(rotation_enabled=False):
    hub = DeviceHub(
        [FakeProvider()],
        Config(
            poll_seconds=45,
            rotation_enabled=rotation_enabled,
        ),
    )
    hub.poll_all(1000.0)
    app = TrayApp.__new__(TrayApp)
    app.logger = logging.getLogger("hub-test-ui")
    app.hub = hub
    app.icon_cache = IconCache()
    app.icon = FakeIcon()
    app._last_icon_key = None
    app._last_title = None
    app._last_menu_signature = menu_signature(hub, False)
    app._autostart_enabled = False
    app._actions = lambda: "actions"
    app._render_menu = lambda: "MENU"
    return app


class SyncUiTests(unittest.TestCase):
    def test_unchanged_ticks_do_not_touch_icon_title_or_menu(self):
        app = make_stub()
        app._sync_ui()
        self.assertEqual(app.icon.image_assignments, 1)
        self.assertEqual(len(app.icon.titles), 1)
        self.assertEqual(app.icon.menu_assignments, 0)  # same signature
        first_image = app.icon.icon
        self.assertEqual(app.icon_cache.builds, 1)

        for _ in range(20):
            app._sync_ui()
        self.assertEqual(app.icon.image_assignments, 1)
        self.assertEqual(len(app.icon.titles), 1)
        self.assertEqual(app.icon.menu_assignments, 0)
        self.assertIs(app.icon.icon, first_image)
        self.assertEqual(app.icon_cache.builds, 1)
        self.assertGreaterEqual(app.icon_cache.hits, 20)

    def test_device_switch_redraws_once_and_cached_device_reuses_image(self):
        app = make_stub(rotation_enabled=True)
        app._sync_ui()
        app.hub.tick_rotation(1030.0)
        app._sync_ui()
        self.assertEqual(app.icon.image_assignments, 2)
        self.assertEqual(app.icon_cache.builds, 2)
        self.assertIn("键盘", app.icon.title)
        keyboard_image = app.icon.icon

        app.hub.tick_rotation(1060.0)  # back to mouse
        app._sync_ui()
        self.assertEqual(app.icon.image_assignments, 3)
        self.assertEqual(app.icon_cache.builds, 2)  # mouse image reused
        self.assertIsNot(app.icon.icon, keyboard_image)

        app.hub.tick_rotation(1090.0)  # keyboard image from cache again
        app._sync_ui()
        self.assertEqual(app.icon.image_assignments, 4)
        self.assertEqual(app.icon_cache.builds, 2)
        self.assertIs(app.icon.icon, keyboard_image)

    def test_menu_rebuilds_on_mode_or_pause_without_redrawing_icon(self):
        app = make_stub()
        app._sync_ui()
        self.assertEqual(app.icon.image_assignments, 1)
        app.hub.set_rotation_enabled(True, 1001.0)
        app._sync_ui()
        self.assertEqual(app.icon.image_assignments, 1)
        self.assertEqual(app.icon.menu_assignments, 1)
        self.assertEqual(app.icon.title, "鼠标: 85% | 键盘: 80%")
        app.hub.set_rotation_paused(True, 1002.0)
        app._sync_ui()
        self.assertEqual(app.icon.image_assignments, 1)
        self.assertEqual(app.icon.menu_assignments, 2)
        self.assertEqual(app.icon.title, "鼠标: 85% | 键盘: 80%")

    def test_lowest_device_change_redraws_once(self):
        app = make_stub()
        app._sync_ui()
        self.assertEqual(app.icon.image_assignments, 1)
        # The mouse drops from 85 % to 70 %, making it the lowest device.
        provider = app.hub.providers[0]
        provider.observations[0] = DeviceObservation(
            "fake:mouse",
            "测试鼠标",
            DeviceKind.MOUSE,
            70,
            False,
            "2.4G 接收器",
            True,
        )
        app.hub.poll_all(1100.0)
        app._sync_ui()
        self.assertEqual(app.icon.image_assignments, 2)
        self.assertEqual(app.icon_cache.builds, 2)
        self.assertEqual(app.icon.title, "鼠标: 70% | 键盘: 80%")
        for _ in range(10):
            app._sync_ui()
        self.assertEqual(app.icon.image_assignments, 2)


class RejectingIcon:
    def __init__(self):
        self.stop_calls = 0

    @property
    def visible(self):
        return False

    @visible.setter
    def visible(self, value):
        raise PermissionError(13, "Access denied")

    def stop(self):
        self.stop_calls += 1


class TraySetupTests(unittest.TestCase):
    def test_icon_registration_failure_exits_instead_of_running_headless(self):
        app = TrayApp.__new__(TrayApp)
        app.logger = logging.getLogger("hub-test-setup")
        app.config = Config()
        app.providers = []
        app._autostart_enabled = False
        app.tray_failed = False
        app.stop_event = threading.Event()
        app.wake_event = threading.Event()
        app.worker_thread = None
        icon = RejectingIcon()

        app._setup(icon)

        self.assertTrue(app.tray_failed)
        self.assertTrue(app.stop_event.is_set())
        self.assertTrue(app.wake_event.is_set())
        self.assertEqual(icon.stop_calls, 1)
        self.assertIsNone(app.worker_thread)


if __name__ == "__main__":
    unittest.main()
