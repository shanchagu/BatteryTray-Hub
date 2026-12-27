"""Display policy tests: lowest-battery focus by default, optional rotation."""

import math
import unittest

from tray_hub.models import Device, DeviceKind, DeviceStatus
from tray_hub.scheduler import (
    DEFAULT_ROTATION_SECONDS,
    ROTATION_CHOICES,
    ROTATION_LABELS,
    RotationScheduler,
)


def device(
    device_id: str,
    kind: DeviceKind,
    percent: int | None,
    *,
    charging: bool | None = False,
    status: DeviceStatus = DeviceStatus.ONLINE,
) -> Device:
    return Device(
        id=device_id,
        name=device_id,
        kind=kind,
        percent=percent,
        charging=charging,
        transport="2.4G 接收器",
        updated_at=100.0,
        status=status,
        last_seen=100.0,
    )


MOUSE = device("mouse", DeviceKind.MOUSE, 85)
KEYBOARD = device("keyboard", DeviceKind.KEYBOARD, 80)
HEADSET = device("headset", DeviceKind.HEADSET, 70)


def rotation_scheduler(**kwargs) -> RotationScheduler:
    values = {"interval_seconds": 15, "rotation_enabled": True}
    values.update(kwargs)
    return RotationScheduler(**values)


class LowestBatteryFocusTests(unittest.TestCase):
    def test_default_mode_shows_the_lowest_non_charging_device(self):
        scheduler = RotationScheduler()
        scheduler.update([MOUSE, KEYBOARD, HEADSET], now=0.0)
        self.assertEqual(scheduler.current_id, "headset")
        self.assertFalse(scheduler.rotation_enabled)
        self.assertFalse(scheduler.can_rotate)
        self.assertEqual(scheduler.next_due(99.0), math.inf)

        # A charging low-battery device does not outrank a fresh non-charging
        # device: charging headset at 5 % still leaves the keyboard on screen.
        charging_headset = device(
            "headset", DeviceKind.HEADSET, 5, charging=True
        )
        scheduler.update([MOUSE, KEYBOARD, charging_headset], now=1.0)
        self.assertEqual(scheduler.current_id, "keyboard")

        # Only when every candidate is charging does the lowest one win.
        charging_mouse = device("mouse", DeviceKind.MOUSE, 15, charging=True)
        charging_keyboard = device("keyboard", DeviceKind.KEYBOARD, 20, charging=True)
        scheduler.update(
            [charging_mouse, charging_keyboard, charging_headset], now=2.0
        )
        self.assertEqual(scheduler.current_id, "headset")

    def test_ties_use_stable_discovery_order(self):
        scheduler = RotationScheduler()
        mouse = device("mouse", DeviceKind.MOUSE, 80)
        keyboard = device("keyboard", DeviceKind.KEYBOARD, 80)
        scheduler.update([mouse, keyboard], now=0.0)
        self.assertEqual(scheduler.current_id, "mouse")
        scheduler.update([keyboard, mouse], now=1.0)
        self.assertEqual(scheduler.current_id, "mouse")

    def test_default_mode_never_rotates_even_after_a_long_time(self):
        scheduler = RotationScheduler()
        scheduler.update([MOUSE, KEYBOARD], now=0.0)
        self.assertEqual(scheduler.current_id, "keyboard")
        for now in (1.0, 100.0, 10000.0):
            self.assertEqual(scheduler.tick(now), "keyboard")
        self.assertEqual(scheduler.current_id, "keyboard")

    def test_pin_overrides_lowest_mode_and_unpin_returns_to_lowest(self):
        scheduler = RotationScheduler()
        scheduler.update([MOUSE, KEYBOARD, HEADSET], now=0.0)
        self.assertTrue(scheduler.set_pinned("mouse", now=1.0))
        self.assertEqual(scheduler.current_id, "mouse")
        self.assertEqual(scheduler.tick(100.0), "mouse")
        self.assertTrue(scheduler.set_pinned(None, now=101.0))
        self.assertEqual(scheduler.current_id, "headset")
        self.assertEqual(scheduler.tick(200.0), "headset")

    def test_switching_from_lowest_to_rotation_and_back(self):
        scheduler = RotationScheduler()
        scheduler.update([MOUSE, KEYBOARD, HEADSET], now=0.0)
        self.assertEqual(scheduler.current_id, "headset")

        scheduler.set_rotation_enabled(True, now=0.0)
        self.assertTrue(scheduler.rotation_enabled)
        self.assertEqual(scheduler.current_id, "headset")
        self.assertEqual(scheduler.next_due(0.0), 30.0)
        self.assertEqual(scheduler.tick(30.0), "mouse")

        scheduler.set_rotation_enabled(False, now=31.0)
        self.assertFalse(scheduler.rotation_enabled)
        self.assertEqual(scheduler.current_id, "headset")
        self.assertEqual(scheduler.tick(100.0), "headset")

    def test_enabling_rotation_clears_a_previous_pause(self):
        scheduler = RotationScheduler(paused=True)
        scheduler.update([MOUSE, KEYBOARD], now=0.0)
        self.assertEqual(scheduler.current_id, "keyboard")
        scheduler.set_rotation_enabled(True, now=0.0)
        self.assertFalse(scheduler.paused)
        self.assertTrue(scheduler.can_rotate)
        self.assertEqual(scheduler.tick(30.0), "mouse")

    def test_pause_flag_does_not_freeze_lowest_mode(self):
        scheduler = RotationScheduler(paused=True)
        scheduler.update([MOUSE, KEYBOARD], now=0.0)
        self.assertEqual(scheduler.current_id, "keyboard")
        low_mouse = device("mouse", DeviceKind.MOUSE, 40)
        scheduler.update([low_mouse, KEYBOARD], now=1.0)
        self.assertEqual(scheduler.current_id, "mouse")

    def test_pinned_device_offline_in_lowest_mode_shows_none_then_lowest(self):
        scheduler = RotationScheduler()
        scheduler.update([MOUSE, KEYBOARD, HEADSET], now=0.0)
        scheduler.set_pinned("keyboard", now=1.0)
        scheduler.update([MOUSE, HEADSET], now=2.0)
        self.assertIsNone(scheduler.current_id)
        self.assertEqual(scheduler.pinned_device, "keyboard")
        scheduler.update([MOUSE, KEYBOARD, HEADSET], now=3.0)
        self.assertEqual(scheduler.current_id, "keyboard")


class RotationTests(unittest.TestCase):
    def test_interval_options_and_default_are_slow_external_device_cadences(self):
        self.assertEqual(ROTATION_CHOICES, (15, 30, 60, 300))
        self.assertEqual(
            ROTATION_LABELS,
            {15: "15 秒", 30: "30 秒", 60: "60 秒", 300: "5 分钟"},
        )
        self.assertEqual(DEFAULT_ROTATION_SECONDS, 30)
        self.assertEqual(RotationScheduler().interval_seconds, 30.0)

    def test_single_device_is_fixed_and_never_rotates(self):
        scheduler = rotation_scheduler()
        scheduler.update([MOUSE], now=0.0)
        self.assertEqual(scheduler.current_id, "mouse")
        self.assertFalse(scheduler.can_rotate)
        self.assertEqual(scheduler.next_due(0.0), math.inf)
        for now in (100.0, 1000.0):
            self.assertEqual(scheduler.tick(now), "mouse")

    def test_round_robin_respects_interval(self):
        scheduler = rotation_scheduler()
        scheduler.update([MOUSE, KEYBOARD, HEADSET], now=0.0)
        self.assertEqual(scheduler.current_id, "mouse")
        self.assertEqual(scheduler.tick(14.9), "mouse")
        self.assertEqual(scheduler.tick(15.0), "keyboard")
        self.assertEqual(scheduler.tick(29.9), "keyboard")
        self.assertEqual(scheduler.tick(30.0), "headset")
        self.assertEqual(scheduler.tick(45.0), "mouse")

    def test_offline_and_no_reading_devices_do_not_participate(self):
        offline = Device(
            id="offline",
            name="offline",
            kind=DeviceKind.GAMEPAD,
            percent=30,
            charging=False,
            transport="蓝牙",
            updated_at=None,
            status=DeviceStatus.OFFLINE,
        )
        sleeping_unknown = Device(
            id="sleeping-unknown",
            name="sleeping",
            kind=DeviceKind.HEADSET,
            percent=None,
            charging=None,
            transport="蓝牙",
            updated_at=None,
            status=DeviceStatus.SLEEPING,
        )
        sleeping_known = Device(
            id="sleeping-known",
            name="sleeping-known",
            kind=DeviceKind.KEYBOARD,
            percent=88,
            charging=None,
            transport="2.4G 接收器",
            updated_at=10.0,
            status=DeviceStatus.SLEEPING,
            last_seen=10.0,
        )
        scheduler = rotation_scheduler()
        scheduler.update([offline, sleeping_unknown, sleeping_known, MOUSE], now=0.0)
        self.assertEqual(scheduler.active_ids, ("sleeping-known", "mouse"))
        self.assertEqual(scheduler.current_id, "sleeping-known")
        self.assertEqual(scheduler.tick(15.0), "mouse")
        self.assertEqual(scheduler.tick(30.0), "sleeping-known")

    def test_pause_freezes_current_and_resume_gives_a_full_interval(self):
        scheduler = rotation_scheduler()
        scheduler.update([MOUSE, KEYBOARD], now=0.0)
        scheduler.set_paused(True, now=1.0)
        self.assertTrue(scheduler.paused)
        self.assertEqual(scheduler.tick(100.0), "mouse")
        self.assertEqual(scheduler.next_due(100.0), math.inf)
        scheduler.set_paused(False, now=101.0)
        self.assertEqual(scheduler.tick(115.9), "mouse")
        self.assertEqual(scheduler.tick(116.0), "keyboard")

    def test_pin_forces_device_and_unpin_resumes_rotation(self):
        scheduler = rotation_scheduler()
        scheduler.update([MOUSE, KEYBOARD, HEADSET], now=0.0)
        self.assertTrue(scheduler.set_pinned("headset", now=1.0))
        self.assertEqual(scheduler.current_id, "headset")
        self.assertFalse(scheduler.can_rotate)
        self.assertEqual(scheduler.tick(100.0), "headset")
        self.assertEqual(scheduler.next_due(100.0), math.inf)
        scheduler.set_pinned(None, now=101.0)
        self.assertEqual(scheduler.current_id, "headset")
        self.assertEqual(scheduler.tick(115.9), "headset")
        self.assertEqual(scheduler.tick(116.0), "mouse")

    def test_pin_refuses_unknown_or_offline_device(self):
        scheduler = rotation_scheduler()
        scheduler.update([MOUSE], now=0.0)
        self.assertFalse(scheduler.set_pinned("offline-device", now=1.0))
        self.assertIsNone(scheduler.pinned_device)
        self.assertEqual(scheduler.current_id, "mouse")

    def test_pinned_device_going_offline_shows_nothing_until_it_returns(self):
        scheduler = rotation_scheduler()
        scheduler.update([MOUSE, KEYBOARD], now=0.0)
        scheduler.set_pinned("keyboard", now=1.0)
        scheduler.update([MOUSE], now=2.0)
        self.assertEqual(scheduler.current_id, None)
        self.assertEqual(scheduler.pinned_device, "keyboard")
        self.assertEqual(scheduler.tick(100.0), None)
        self.assertEqual(scheduler.next_due(100.0), math.inf)
        scheduler.update([MOUSE, KEYBOARD], now=101.0)
        self.assertEqual(scheduler.current_id, "keyboard")

    def test_unpin_after_pinned_offline_recovers_the_first_available_device(self):
        scheduler = rotation_scheduler()
        scheduler.update([MOUSE, KEYBOARD, HEADSET], now=0.0)
        scheduler.set_pinned("keyboard", now=1.0)
        scheduler.update([MOUSE, HEADSET], now=2.0)
        self.assertIsNone(scheduler.current_id)
        scheduler.set_pinned(None, now=3.0)
        self.assertEqual(scheduler.current_id, "mouse")
        self.assertTrue(scheduler.can_rotate)
        self.assertEqual(scheduler.tick(18.0), "headset")

    def test_persisted_pin_is_used_when_the_device_is_active(self):
        scheduler = rotation_scheduler(pinned_device="keyboard")
        scheduler.update([MOUSE, KEYBOARD], now=0.0)
        self.assertEqual(scheduler.current_id, "keyboard")
        self.assertEqual(scheduler.pinned_device, "keyboard")

    def test_new_urgent_device_jumps_the_queue_and_gets_a_longer_dwell(self):
        scheduler = rotation_scheduler()
        scheduler.update([MOUSE, KEYBOARD, HEADSET], now=0.0)
        self.assertEqual(scheduler.current_id, "mouse")
        low_keyboard = device("keyboard", DeviceKind.KEYBOARD, 15)
        scheduler.update([MOUSE, low_keyboard, HEADSET], now=2.0)
        self.assertEqual(scheduler.current_id, "keyboard")  # immediate jump
        self.assertEqual(scheduler.active_ids[0], "keyboard")  # front of queue
        self.assertEqual(scheduler.next_due(2.0), 32.0)  # 2 x 15s dwell
        self.assertEqual(scheduler.tick(31.9), "keyboard")
        self.assertEqual(scheduler.tick(32.0), "mouse")
        self.assertEqual(scheduler.tick(47.0), "headset")
        self.assertEqual(scheduler.tick(62.0), "keyboard")

    def test_multiple_urgent_devices_are_ordered_lowest_first(self):
        scheduler = rotation_scheduler()
        low_keyboard = device("keyboard", DeviceKind.KEYBOARD, 14)
        lower_headset = device("headset", DeviceKind.HEADSET, 9)
        scheduler.update([MOUSE, low_keyboard, lower_headset], now=0.0)
        self.assertEqual(scheduler.active_ids, ("headset", "keyboard", "mouse"))
        self.assertEqual(scheduler.current_id, "headset")

    def test_current_device_becoming_urgent_keeps_its_screen_time(self):
        scheduler = rotation_scheduler()
        scheduler.update([MOUSE, KEYBOARD], now=0.0)
        scheduler.tick(15.0)
        self.assertEqual(scheduler.current_id, "keyboard")
        low_keyboard = device("keyboard", DeviceKind.KEYBOARD, 12)
        scheduler.update([MOUSE, low_keyboard], now=16.0)
        self.assertEqual(scheduler.current_id, "keyboard")
        self.assertEqual(scheduler.next_due(16.0), 46.0)
        self.assertEqual(scheduler.tick(45.9), "keyboard")
        self.assertEqual(scheduler.tick(46.0), "mouse")

    def test_urgent_takeover_is_capped_to_one_minute_on_five_minute_rotation(self):
        scheduler = rotation_scheduler(interval_seconds=300)
        scheduler.update([MOUSE, KEYBOARD], now=0.0)
        self.assertEqual(scheduler.current_id, "mouse")
        low_keyboard = device("keyboard", DeviceKind.KEYBOARD, 12)
        scheduler.update([MOUSE, low_keyboard], now=2.0)
        self.assertEqual(scheduler.current_id, "keyboard")
        self.assertEqual(scheduler.next_due(2.0), 62.0)
        self.assertEqual(scheduler.tick(61.9), "keyboard")
        self.assertEqual(scheduler.tick(62.0), "mouse")
        self.assertEqual(scheduler.next_due(62.0), 362.0)

    def test_pinned_device_is_not_displaced_by_urgent_preemption(self):
        scheduler = rotation_scheduler(interval_seconds=30)
        scheduler.update([MOUSE, KEYBOARD], now=0.0)
        self.assertTrue(scheduler.set_pinned("mouse", now=1.0))
        low_keyboard = device("keyboard", DeviceKind.KEYBOARD, 12)
        scheduler.update([MOUSE, low_keyboard], now=2.0)
        self.assertEqual(scheduler.current_id, "mouse")
        self.assertEqual(scheduler.next_due(2.0), math.inf)
        self.assertEqual(scheduler.tick(1000.0), "mouse")

    def test_charging_low_battery_is_not_urgent(self):
        scheduler = rotation_scheduler()
        charging = device("mouse", DeviceKind.MOUSE, 15, charging=True)
        scheduler.update([charging, KEYBOARD], now=0.0)
        self.assertEqual(scheduler.active_ids, ("mouse", "keyboard"))
        self.assertEqual(scheduler.next_due(0.0), 15.0)

    def test_invalid_interval_does_not_change_configured_value(self):
        scheduler = rotation_scheduler()
        with self.assertRaises(ValueError):
            scheduler.set_interval(7)
        self.assertEqual(scheduler.interval_seconds, 15.0)
        scheduler.set_interval(60)
        self.assertEqual(scheduler.interval_seconds, 60.0)

    def test_toggle_pinned_returns_application_result(self):
        scheduler = rotation_scheduler()
        scheduler.update([MOUSE, KEYBOARD], now=0.0)
        self.assertTrue(scheduler.toggle_pinned("keyboard", now=1.0))
        self.assertEqual(scheduler.pinned_device, "keyboard")
        self.assertTrue(scheduler.toggle_pinned("keyboard", now=2.0))
        self.assertIsNone(scheduler.pinned_device)
        self.assertTrue(scheduler.toggle_pinned("mouse", now=3.0))
        self.assertEqual(scheduler.pinned_device, "mouse")
        self.assertFalse(scheduler.toggle_pinned("offline", now=4.0))
        self.assertEqual(scheduler.pinned_device, "mouse")


if __name__ == "__main__":
    unittest.main()
