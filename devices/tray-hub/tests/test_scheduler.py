"""Rotation rules: only eligible devices, pause/pin, urgency jumps and dwell."""

import math
import unittest

from tray_hub.models import Device, DeviceKind, DeviceStatus
from tray_hub.scheduler import RotationScheduler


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


class RotationTests(unittest.TestCase):
    def test_single_device_is_fixed_and_never_rotates(self):
        scheduler = RotationScheduler(interval_seconds=4)
        scheduler.update([MOUSE], now=0.0)
        self.assertEqual(scheduler.current_id, "mouse")
        self.assertFalse(scheduler.can_rotate)
        self.assertEqual(scheduler.next_due(0.0), math.inf)
        for now in (100.0, 1000.0):
            self.assertEqual(scheduler.tick(now), "mouse")
        self.assertEqual(scheduler.current_id, "mouse")

    def test_round_robin_respects_interval(self):
        scheduler = RotationScheduler(interval_seconds=4)
        scheduler.update([MOUSE, KEYBOARD, HEADSET], now=0.0)
        self.assertEqual(scheduler.current_id, "mouse")
        self.assertEqual(scheduler.tick(3.9), "mouse")
        self.assertEqual(scheduler.tick(4.0), "keyboard")
        self.assertEqual(scheduler.tick(7.9), "keyboard")
        self.assertEqual(scheduler.tick(8.0), "headset")
        self.assertEqual(scheduler.tick(12.0), "mouse")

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
        scheduler = RotationScheduler()
        scheduler.update([offline, sleeping_unknown, sleeping_known, MOUSE], now=0.0)
        self.assertEqual(scheduler.active_ids, ("sleeping-known", "mouse"))
        self.assertEqual(scheduler.current_id, "sleeping-known")
        self.assertEqual(scheduler.tick(4.0), "mouse")
        self.assertEqual(scheduler.tick(8.0), "sleeping-known")

    def test_pause_freezes_current_and_resume_gives_a_full_interval(self):
        scheduler = RotationScheduler()
        scheduler.update([MOUSE, KEYBOARD], now=0.0)
        scheduler.set_paused(True, now=1.0)
        self.assertTrue(scheduler.paused)
        self.assertEqual(scheduler.tick(100.0), "mouse")
        self.assertEqual(scheduler.next_due(100.0), math.inf)
        scheduler.set_paused(False, now=101.0)
        self.assertEqual(scheduler.tick(104.9), "mouse")
        self.assertEqual(scheduler.tick(105.0), "keyboard")

    def test_pin_forces_device_and_unpin_resumes_rotation(self):
        scheduler = RotationScheduler()
        scheduler.update([MOUSE, KEYBOARD, HEADSET], now=0.0)
        self.assertTrue(scheduler.set_pinned("headset", now=1.0))
        self.assertEqual(scheduler.current_id, "headset")
        self.assertFalse(scheduler.can_rotate)
        self.assertEqual(scheduler.tick(100.0), "headset")
        self.assertEqual(scheduler.next_due(100.0), math.inf)
        scheduler.set_pinned(None, now=101.0)
        self.assertEqual(scheduler.current_id, "headset")
        self.assertEqual(scheduler.tick(104.9), "headset")
        self.assertEqual(scheduler.tick(105.0), "mouse")

    def test_pin_refuses_unknown_or_offline_device(self):
        scheduler = RotationScheduler()
        scheduler.update([MOUSE], now=0.0)
        self.assertFalse(scheduler.set_pinned("offline-device", now=1.0))
        self.assertIsNone(scheduler.pinned_device)
        self.assertEqual(scheduler.current_id, "mouse")

    def test_pinned_device_going_offline_shows_nothing_until_it_returns(self):
        scheduler = RotationScheduler()
        scheduler.update([MOUSE, KEYBOARD], now=0.0)
        scheduler.set_pinned("keyboard", now=1.0)
        scheduler.update([MOUSE], now=2.0)
        self.assertEqual(scheduler.current_id, None)
        self.assertEqual(scheduler.pinned_device, "keyboard")
        self.assertEqual(scheduler.tick(100.0), None)
        self.assertEqual(scheduler.next_due(100.0), math.inf)
        # The lock is preserved, so the keyboard comes back when it reappears.
        scheduler.update([MOUSE, KEYBOARD], now=101.0)
        self.assertEqual(scheduler.current_id, "keyboard")

    def test_unpin_after_pinned_offline_recovers_the_first_available_device(self):
        scheduler = RotationScheduler()
        scheduler.update([MOUSE, KEYBOARD, HEADSET], now=0.0)
        scheduler.set_pinned("keyboard", now=1.0)
        scheduler.update([MOUSE, HEADSET], now=2.0)
        self.assertIsNone(scheduler.current_id)
        scheduler.set_pinned(None, now=3.0)
        self.assertEqual(scheduler.current_id, "mouse")
        self.assertTrue(scheduler.can_rotate)
        self.assertEqual(scheduler.tick(7.0), "headset")

    def test_persisted_pin_is_used_when_the_device_is_active(self):
        scheduler = RotationScheduler(pinned_device="keyboard")
        scheduler.update([MOUSE, KEYBOARD], now=0.0)
        self.assertEqual(scheduler.current_id, "keyboard")
        self.assertEqual(scheduler.pinned_device, "keyboard")

    def test_new_urgent_device_jumps_the_queue_and_gets_a_longer_dwell(self):
        scheduler = RotationScheduler(interval_seconds=4)
        scheduler.update([MOUSE, KEYBOARD, HEADSET], now=0.0)
        self.assertEqual(scheduler.current_id, "mouse")
        low_keyboard = device("keyboard", DeviceKind.KEYBOARD, 15)
        scheduler.update([MOUSE, low_keyboard, HEADSET], now=2.0)
        self.assertEqual(scheduler.current_id, "keyboard")  # immediate jump
        self.assertEqual(scheduler.active_ids[0], "keyboard")  # front of queue
        self.assertEqual(scheduler.next_due(2.0), 10.0)  # 2 x 4s dwell
        self.assertEqual(scheduler.tick(9.9), "keyboard")
        self.assertEqual(scheduler.tick(10.0), "mouse")
        self.assertEqual(scheduler.tick(14.0), "headset")
        self.assertEqual(scheduler.tick(18.0), "keyboard")

    def test_multiple_urgent_devices_are_ordered_lowest_first(self):
        scheduler = RotationScheduler()
        low_keyboard = device("keyboard", DeviceKind.KEYBOARD, 18)
        lower_headset = device("headset", DeviceKind.HEADSET, 9)
        scheduler.update([MOUSE, low_keyboard, lower_headset], now=0.0)
        self.assertEqual(scheduler.active_ids, ("headset", "keyboard", "mouse"))
        self.assertEqual(scheduler.current_id, "headset")

    def test_current_device_becoming_urgent_keeps_its_screen_time(self):
        scheduler = RotationScheduler(interval_seconds=4)
        scheduler.update([MOUSE, KEYBOARD], now=0.0)
        scheduler.tick(4.0)
        self.assertEqual(scheduler.current_id, "keyboard")
        low_keyboard = device("keyboard", DeviceKind.KEYBOARD, 12)
        scheduler.update([MOUSE, low_keyboard], now=5.0)
        self.assertEqual(scheduler.current_id, "keyboard")
        self.assertEqual(scheduler.next_due(5.0), 13.0)
        self.assertEqual(scheduler.tick(12.9), "keyboard")
        self.assertEqual(scheduler.tick(13.0), "mouse")

    def test_charging_low_battery_is_not_urgent(self):
        scheduler = RotationScheduler()
        charging = device(
            "mouse", DeviceKind.MOUSE, 15, charging=True
        )
        scheduler.update([charging, KEYBOARD], now=0.0)
        self.assertEqual(scheduler.active_ids, ("mouse", "keyboard"))
        self.assertEqual(scheduler.next_due(0.0), 4.0)

    def test_invalid_interval_does_not_change_configured_value(self):
        scheduler = RotationScheduler()
        with self.assertRaises(ValueError):
            scheduler.set_interval(7)
        self.assertEqual(scheduler.interval_seconds, 4.0)
        scheduler.set_interval(5)
        self.assertEqual(scheduler.interval_seconds, 5.0)

    def test_toggle_pinned_returns_application_result(self):
        scheduler = RotationScheduler()
        scheduler.update([MOUSE, KEYBOARD], now=0.0)
        self.assertTrue(scheduler.toggle_pinned("keyboard", now=1.0))
        self.assertEqual(scheduler.pinned_device, "keyboard")
        self.assertTrue(scheduler.toggle_pinned("keyboard", now=2.0))
        self.assertIsNone(scheduler.pinned_device)
        self.assertTrue(scheduler.toggle_pinned("mouse", now=3.0))
        self.assertEqual(scheduler.pinned_device, "mouse")
        self.assertTrue(scheduler.toggle_pinned("offline", now=4.0) is False)
        self.assertEqual(scheduler.pinned_device, "mouse")


if __name__ == "__main__":
    unittest.main()
