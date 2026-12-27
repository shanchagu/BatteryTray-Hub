"""Menu structure, labels, tooltip copy and callback wiring."""

import unittest

from providers.base import ProviderInfo
from tray_hub.hub import DeviceHub
from tray_hub.menu import (
    MenuActions,
    build_menu,
    device_detail_lines,
    device_menu_title,
    menu_signature,
    menu_summary,
    tooltip_text,
)
from tray_hub.models import DeviceKind, DeviceObservation, DeviceStatus
from tray_hub.state import Config


def obs(device_id, kind, percent, *, present=True, charging=False, note=""):
    return DeviceObservation(
        id=device_id,
        name=f"设备-{device_id}",
        kind=kind,
        percent=percent,
        charging=charging,
        transport="2.4G 接收器" if kind is not DeviceKind.HEADSET else "蓝牙",
        present=present,
        note=note,
    )


class FakeProvider:
    id = "fake"
    info = ProviderInfo("fake", "测试采集器")

    def __init__(self, observations):
        self.observations = list(observations)

    def poll(self, now):
        return list(self.observations)

    def topology_signature(self):
        return tuple((o.id, o.present) for o in self.observations)


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.provider = FakeProvider(
            [
                obs("mouse", DeviceKind.MOUSE, 85),
                obs("keyboard", DeviceKind.KEYBOARD, 80),
            ]
        )
        self.hub = DeviceHub([self.provider], Config(poll_minutes=30, rotation_seconds=4))
        self.hub.poll_all(1000.0)

    def labels(self, menu):
        return [str(item.text) for item in menu.items]

    def test_top_level_lists_devices_and_controls(self):
        menu = build_menu(
            self.hub,
            MenuActions(*([lambda *args: None] * 8)),
            autostart_enabled=False,
        )
        labels = self.labels(menu)
        self.assertEqual(labels[0], "已识别 2 台 · 已接入 2 台")
        self.assertIn("鼠标  ·  85%  ·  2.4G 接收器", labels[1])
        self.assertIn("键盘  ·  80%  ·  2.4G 接收器", labels[2])
        self.assertIn("暂停轮播", labels)
        self.assertIn("轮播间隔", labels)
        self.assertIn("固定显示", labels)
        self.assertIn("电量刷新间隔", labels)
        self.assertIn("重新扫描设备", labels)
        self.assertIn("开机自启（当前用户）", labels)
        self.assertIn("退出", labels)
        self.assertTrue(menu.items[-2].enabled)
        self.assertTrue(menu.items[1].submenu is not None)
        self.assertTrue(menu.items[1].enabled)

    def test_device_submenu_has_details_pin_and_refresh(self):
        menu = build_menu(
            self.hub,
            MenuActions(*([lambda *args: None] * 8)),
            autostart_enabled=False,
        )
        submenu = menu.items[1].submenu
        labels = self.labels(submenu)
        self.assertIn("设备：设备-mouse", labels)
        self.assertIn("状态：在线", labels)
        self.assertIn("电量：85%", labels)
        self.assertIn("连接：2.4G 接收器", labels)
        self.assertIn("充电：未充电", labels)
        self.assertTrue(any(label.startswith("更新：") for label in labels))
        self.assertIn("固定显示该设备", labels)
        self.assertIn("立即刷新", labels)

    def test_offline_device_is_disabled_and_grey_in_the_native_menu(self):
        self.provider.observations = [
            obs("mouse", DeviceKind.MOUSE, 85),
            obs("keyboard", DeviceKind.KEYBOARD, None, present=False, note="拔掉了"),
        ]
        self.hub.poll_all(1010.0)
        menu = build_menu(
            self.hub,
            MenuActions(*([lambda *args: None] * 8)),
            autostart_enabled=False,
        )
        labels = self.labels(menu)
        index = next(i for i, label in enumerate(labels) if label.startswith("键盘"))
        self.assertFalse(menu.items[index].enabled)
        self.assertTrue(menu.items[index].submenu is None)
        self.assertEqual(labels[0], "已识别 2 台 · 已接入 1 台")

    def test_summary_with_no_devices(self):
        self.assertEqual(menu_summary([], 0), "尚未识别到设备")
        self.provider.observations = []
        hub = DeviceHub([self.provider], Config())
        hub.poll_all(1000.0)
        self.assertEqual(menu_summary(hub.snapshot(), hub.active_count()), "尚未识别到设备")

    def test_menu_signature_changes_for_settings_and_devices(self):
        before = menu_signature(self.hub, False)
        self.assertEqual(before, menu_signature(self.hub, False))
        self.assertNotEqual(before, menu_signature(self.hub, True))
        self.hub.set_rotation_paused(True, 1001.0)
        self.assertNotEqual(before, menu_signature(self.hub, False))
        before = menu_signature(self.hub, False)
        self.hub.set_pinned("mouse", 1002.0)
        self.assertNotEqual(before, menu_signature(self.hub, False))
        before = menu_signature(self.hub, False)
        self.provider.observations = [
            obs("mouse", DeviceKind.MOUSE, 84),
            obs("keyboard", DeviceKind.KEYBOARD, 80),
        ]
        self.hub.poll_all(1020.0)
        self.assertNotEqual(before, menu_signature(self.hub, False))

    def test_callbacks_are_wired(self):
        calls = []

        def record(name):
            return lambda *args: calls.append((name, args))

        actions = MenuActions(
            toggle_pause=record("pause"),
            set_rotation_seconds=record("rotation"),
            set_pinned=record("pin"),
            refresh_device=record("refresh"),
            rescan=record("rescan"),
            set_poll_minutes=record("poll"),
            toggle_autostart=record("autostart"),
            quit=record("quit"),
        )
        menu = build_menu(self.hub, actions, autostart_enabled=False)
        items = {str(item.text): item for item in menu.items}
        items["暂停轮播"](None)
        items["重新扫描设备"](None)
        items["退出"](None)
        rotation_items = {str(i.text): i for i in items["轮播间隔"].submenu.items}
        rotation_items["5 秒"](None)
        refresh_items = {
            str(i.text): i for i in items["电量刷新间隔"].submenu.items
        }
        refresh_items["60 分钟"](None)
        self.assertEqual(
            calls,
            [
                ("pause", ()),
                ("rescan", ()),
                ("quit", ()),
                ("rotation", (5,)),
                ("poll", (60,)),
            ],
        )

    def test_detail_lines_for_sleeping_offline_and_unknown_charging(self):
        self.provider.observations = [
            obs("mouse", DeviceKind.MOUSE, 85, charging=None),
            obs(
                "keyboard",
                DeviceKind.KEYBOARD,
                None,
                present=True,
                note="键盘休眠",
            ),
        ]
        self.hub.poll_all(1000.0)
        keyboard = self.hub.get_device("keyboard")
        self.assertEqual(keyboard.status, DeviceStatus.SLEEPING)
        lines = device_detail_lines(keyboard)
        self.assertTrue(any(line.startswith("状态：休眠（最后在线 ") for line in lines))
        self.assertIn("电量：80%", lines)
        self.assertIn("提示：键盘休眠", lines)
        mouse = self.hub.get_device("mouse")
        self.assertIn("充电：充电状态未知", device_detail_lines(mouse))


class TooltipTests(unittest.TestCase):
    def setUp(self):
        self.provider = FakeProvider(
            [
                obs("mouse", DeviceKind.MOUSE, 85),
                obs("keyboard", DeviceKind.KEYBOARD, 80),
            ]
        )
        self.hub = DeviceHub([self.provider], Config(poll_minutes=30, rotation_seconds=4))
        self.hub.poll_all(1000.0)

    def test_basic_tooltip(self):
        self.assertEqual(
            tooltip_text(self.hub),
            "当前：鼠标 85%｜共 2 台已接入",
        )

    def test_low_battery_warning(self):
        self.provider.observations[1] = obs("keyboard", DeviceKind.KEYBOARD, 15)
        self.hub.poll_all(1004.0)
        self.assertEqual(
            tooltip_text(self.hub),
            "当前：键盘 15%（低电）｜共 2 台已接入",
        )

    def test_sleeping_marker_and_pause_suffix(self):
        self.provider.observations[0] = obs(
            "mouse", DeviceKind.MOUSE, None, present=True, note="鼠标休眠"
        )
        self.hub.poll_all(1004.0)
        # The previously-read mouse keeps its 85% while sleeping; pin it to
        # make the tooltip deterministic.
        self.hub.set_pinned("mouse", 1005.0)
        self.provider.observations[0] = obs(
            "mouse", DeviceKind.MOUSE, None, present=True, note="鼠标休眠"
        )
        self.hub.poll_all(1006.0)
        self.assertEqual(
            tooltip_text(self.hub),
            "固定：鼠标 85%（休眠，上次读数）｜共 2 台已接入",
        )
        self.hub.set_rotation_paused(True, 1007.0)
        self.assertIn("轮播已暂停", tooltip_text(self.hub))

    def test_pinned_offline_device_is_reported(self):
        self.hub.set_pinned("keyboard", 1001.0)
        self.provider.observations = [
            obs("mouse", DeviceKind.MOUSE, 85),
            obs("keyboard", DeviceKind.KEYBOARD, None, present=False),
        ]
        self.hub.poll_all(1002.0)
        self.assertEqual(
            tooltip_text(self.hub),
            "固定：键盘（当前离线）｜共 1 台已接入",
        )

    def test_no_devices_tooltip(self):
        self.provider.observations = []
        hub = DeviceHub([self.provider], Config())
        hub.poll_all(1000.0)
        self.assertEqual(tooltip_text(hub), "当前：暂无在线设备｜共 0 台已接入")
        self.assertLessEqual(len(tooltip_text(hub)), 127)


if __name__ == "__main__":
    unittest.main()
