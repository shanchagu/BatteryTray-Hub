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


def noop_actions() -> MenuActions:
    return MenuActions(*([lambda *args: None] * 12))


class MenuTests(unittest.TestCase):
    def setUp(self):
        self.provider = FakeProvider(
            [
                obs("mouse", DeviceKind.MOUSE, 85),
                obs("keyboard", DeviceKind.KEYBOARD, 80),
            ]
        )
        self.hub = DeviceHub([self.provider], Config(poll_seconds=45))
        self.hub.poll_all(1000.0)

    def labels(self, menu):
        return [str(item.text) for item in menu.items]

    def test_top_level_lists_devices_and_controls(self):
        menu = build_menu(
            self.hub,
            noop_actions(),
            autostart_enabled=False,
        )
        labels = self.labels(menu)
        self.assertEqual(labels[0], "已识别 2 台 · 已接入 2 台")
        self.assertIn("鼠标  ·  85%  ·  2.4G 接收器", labels[1])
        self.assertIn("键盘  ·  80%  ·  2.4G 接收器", labels[2])
        self.assertIn("暂停轮播", labels)
        self.assertIn("显示模式", labels)
        self.assertIn("轮播间隔", labels)
        self.assertIn("固定显示", labels)
        self.assertIn("电量刷新间隔", labels)
        self.assertIn("重新扫描设备", labels)
        self.assertIn("开机自启（当前用户）", labels)
        self.assertIn("退出", labels)
        self.assertTrue(menu.items[-2].enabled)
        self.assertTrue(menu.items[1].submenu is not None)
        self.assertTrue(menu.items[1].enabled)
        items = {str(item.text): item for item in menu.items}
        self.assertFalse(items["暂停轮播"].enabled)
        self.assertFalse(items["轮播间隔"].enabled)
        mode = {str(item.text): item for item in items["显示模式"].submenu.items}
        self.assertTrue(mode["最低电量优先"].checked)
        self.assertFalse(mode["轮播全部设备"].checked)

    def test_enabling_rotation_unlocks_pause_and_interval(self):
        self.hub.set_rotation_enabled(True, 1001.0)
        menu = build_menu(self.hub, noop_actions(), autostart_enabled=False)
        items = {str(item.text): item for item in menu.items}
        self.assertTrue(items["暂停轮播"].enabled)
        self.assertTrue(items["轮播间隔"].enabled)
        interval_items = list(items["轮播间隔"].submenu.items)
        self.assertEqual(
            [str(item.text) for item in interval_items],
            ["15 秒", "30 秒", "60 秒", "5 分钟"],
        )
        checked = [item for item in interval_items if item.checked]
        self.assertEqual(len(checked), 1)
        self.assertEqual(str(checked[0].text), "30 秒")
        mode = {str(item.text): item for item in items["显示模式"].submenu.items}
        self.assertFalse(mode["最低电量优先"].checked)
        self.assertTrue(mode["轮播全部设备"].checked)

    def test_device_submenu_has_details_pin_and_refresh(self):
        menu = build_menu(
            self.hub,
            noop_actions(),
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

    def test_offline_device_has_a_manual_remove_submenu(self):
        self.provider.observations = [
            obs("mouse", DeviceKind.MOUSE, 85),
            obs("keyboard", DeviceKind.KEYBOARD, None, present=False, note="拔掉了"),
        ]
        self.hub.poll_all(1010.0)
        menu = build_menu(
            self.hub,
            noop_actions(),
            autostart_enabled=False,
        )
        labels = self.labels(menu)
        index = next(i for i, label in enumerate(labels) if label.startswith("键盘"))
        self.assertTrue(menu.items[index].enabled)
        self.assertTrue(menu.items[index].submenu is not None)
        submenu_labels = self.labels(menu.items[index].submenu)
        self.assertIn("移除离线记录", submenu_labels)
        detail = next(i for i, label in enumerate(submenu_labels) if label.startswith("状态：离线"))
        self.assertFalse(menu.items[index].submenu.items[detail].enabled)
        self.assertEqual(labels[0], "已识别 2 台 · 已接入 1 台")

    def test_summary_with_no_devices(self):
        self.assertEqual(menu_summary([], 0), "尚未识别到设备")
        self.provider.observations = []
        hub = DeviceHub([self.provider], Config())
        hub.poll_all(1000.0)
        self.assertEqual(menu_summary(hub.snapshot(), hub.active_count()), "尚未识别到设备")

    def test_unrecognized_hid_is_hidden_and_counts_use_rendered_list(self):
        provider = FakeProvider(
            [
                obs("mouse", DeviceKind.MOUSE, 85),
                DeviceObservation(
                    id="unknown-hid",
                    name="未识别 HID 设备",
                    kind=DeviceKind.OTHER,
                    percent=None,
                    charging=None,
                    transport="2.4G 接收器",
                    present=True,
                    note="已连接（无电量协议）",
                    online_only=True,
                    status_reason="NoProfile",
                    logical_key="hid24g:1234:5678:other",
                    recognized=False,
                ),
            ]
        )
        hub = DeviceHub([provider], Config())
        hub.poll_all(1000.0)
        menu = build_menu(hub, noop_actions(), autostart_enabled=False)
        labels = self.labels(menu)
        self.assertEqual(labels[0], "已识别 1 台 · 已接入 1 台")
        self.assertFalse(any("未识别 HID 设备" in label for label in labels))
        self.assertNotIn("未识别", tooltip_text(hub))

        hub.config.show_unrecognized_hid = True
        menu = build_menu(hub, noop_actions(), autostart_enabled=False)
        labels = self.labels(menu)
        self.assertEqual(labels[0], "已识别 2 台 · 已接入 2 台")
        self.assertTrue(any(label.startswith("设备  ·  已连接（无电量协议）") for label in labels))
        self.assertEqual(tooltip_text(hub).count("已连接（无电量协议）"), 1)

    def test_menu_signature_changes_for_settings_and_devices(self):
        before = menu_signature(self.hub, False)
        self.assertEqual(before, menu_signature(self.hub, False))
        self.assertNotEqual(before, menu_signature(self.hub, True))
        self.hub.set_rotation_paused(True, 1001.0)
        self.assertNotEqual(before, menu_signature(self.hub, False))
        before = menu_signature(self.hub, False)
        self.hub.set_rotation_enabled(True, 1001.5)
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

    def test_poll_interval_menu_offers_long_choices(self):
        menu = build_menu(self.hub, noop_actions(), autostart_enabled=False)
        items = {str(item.text): item for item in menu.items}
        labels = [
            str(item.text)
            for item in items["电量刷新间隔"].submenu.items
        ]
        self.assertEqual(
            labels,
            [
                "30 秒",
                "45 秒",
                "60 秒",
                "5 分钟",
                "15 分钟",
                "30 分钟",
                "1 小时",
            ],
        )

    def test_callbacks_are_wired(self):
        calls = []

        def record(name):
            return lambda *args: calls.append((name, args))

        actions = MenuActions(
            toggle_pause=record("pause"),
            set_rotation_enabled=record("mode"),
            set_rotation_seconds=record("rotation"),
            set_pinned=record("pin"),
            refresh_device=record("refresh"),
            remove_device=record("remove"),
            rescan=record("rescan"),
            set_poll_seconds=record("poll"),
            toggle_show_unrecognized=record("show-unknown"),
            toggle_show_unknown_usb_transport=record("show-usb-unknown"),
            toggle_autostart=record("autostart"),
            quit=record("quit"),
        )
        menu = build_menu(self.hub, actions, autostart_enabled=False)
        items = {str(item.text): item for item in menu.items}
        mode_items = {str(i.text): i for i in items["显示模式"].submenu.items}
        mode_items["轮播全部设备"](None)
        items["暂停轮播"](None)
        items["重新扫描设备"](None)
        items["退出"](None)
        rotation_items = {str(i.text): i for i in items["轮播间隔"].submenu.items}
        rotation_items["5 分钟"](None)
        refresh_items = {
            str(i.text): i for i in items["电量刷新间隔"].submenu.items
        }
        refresh_items["60 秒"](None)
        items["显示未识别设备"](None)
        items["显示 USB 未知连接"](None)
        self.assertEqual(
            calls,
            [
                ("mode", (True,)),
                ("pause", ()),
                ("rescan", ()),
                ("quit", ()),
                ("rotation", (300,)),
                ("poll", (60,)),
                ("show-unknown", ()),
                ("show-usb-unknown", ()),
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

    def test_unknown_usb_transport_switch_changes_detail_label(self):
        self.provider.observations = [
            DeviceObservation(
                id="usb-keyboard",
                name="USB Keyboard",
                kind=DeviceKind.KEYBOARD,
                percent=80,
                charging=False,
                transport="USB 有线",
                present=True,
            )
        ]
        self.hub.poll_all(1001.0)
        keyboard = self.hub.get_device("usb-keyboard")
        self.assertIn("连接：USB 有线", device_detail_lines(keyboard))
        self.assertIn(
            "连接：USB HID（有线/接收器未知）",
            device_detail_lines(keyboard, True),
        )
        self.hub.config.show_unknown_usb_transport = True
        menu = build_menu(self.hub, noop_actions(), autostart_enabled=False)
        self.assertIn("显示 USB 未知连接", self.labels(menu))
        keyboard_item = next(
            item
            for item in menu.items
            if "USB HID（有线/接收器未知）" in str(item.text)
        )
        detail = [str(item.text) for item in keyboard_item.submenu.items]
        self.assertIn(
            "连接：USB HID（有线/接收器未知）",
            detail,
        )


class TooltipTests(unittest.TestCase):
    def setUp(self):
        self.provider = FakeProvider(
            [
                obs("mouse", DeviceKind.MOUSE, 85),
                obs("keyboard", DeviceKind.KEYBOARD, 80),
            ]
        )
        self.hub = DeviceHub([self.provider], Config(poll_seconds=45))
        self.hub.poll_all(1000.0)

    def test_basic_tooltip(self):
        self.assertEqual(
            tooltip_text(self.hub),
            "鼠标: 85% | 键盘: 80%",
        )

    def test_low_battery_warning(self):
        self.provider.observations[1] = obs("keyboard", DeviceKind.KEYBOARD, 15)
        self.hub.poll_all(1004.0)
        self.assertEqual(
            tooltip_text(self.hub),
            "鼠标: 85% | 键盘: 15%",
        )

    def test_charging_status_is_included(self):
        self.provider.observations[0] = obs(
            "mouse", DeviceKind.MOUSE, 85, charging=True
        )
        self.hub.poll_all(1004.0)
        self.assertEqual(
            tooltip_text(self.hub),
            "鼠标: 85%（充电中） | 键盘: 80%",
        )

    def test_sleeping_marker_in_full_detail(self):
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
            "鼠标: 85%（休眠） | 键盘: 80%",
        )
        self.hub.set_rotation_paused(True, 1007.0)
        self.assertNotIn("暂停", tooltip_text(self.hub))

    def test_pinned_offline_device_is_reported(self):
        self.hub.set_pinned("keyboard", 1001.0)
        self.provider.observations = [
            obs("mouse", DeviceKind.MOUSE, 85),
            obs("keyboard", DeviceKind.KEYBOARD, None, present=False),
        ]
        self.hub.poll_all(1002.0)
        self.assertEqual(
            tooltip_text(self.hub),
            "鼠标: 85% | 键盘: 离线",
        )

    def test_no_devices_tooltip(self):
        self.provider.observations = []
        hub = DeviceHub([self.provider], Config())
        hub.poll_all(1000.0)
        self.assertEqual(tooltip_text(hub), "暂无设备")
        self.assertLessEqual(len(tooltip_text(hub)), 127)

    def test_all_four_device_kinds_with_statuses(self):
        provider = FakeProvider(
            [
                obs("mouse", DeviceKind.MOUSE, 85),
                obs("keyboard", DeviceKind.KEYBOARD, 91),
                obs("headset", DeviceKind.HEADSET, 9),
                obs("gamepad", DeviceKind.GAMEPAD, None, present=False),
            ]
        )
        hub = DeviceHub([provider], Config(poll_seconds=45))
        hub.poll_all(1000.0)
        provider.observations[1] = obs(
            "keyboard", DeviceKind.KEYBOARD, None, present=True, note="休眠"
        )
        hub.poll_all(1004.0)
        self.assertEqual(
            tooltip_text(hub),
            "鼠标: 85% | 键盘: 91%（休眠） | 耳机: 9% | 手柄: 离线",
        )
        self.assertLessEqual(len(tooltip_text(hub)), 127)


if __name__ == "__main__":
    unittest.main()
