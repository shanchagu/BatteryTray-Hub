"""State-machine tests for the provider-independent Device model."""

import unittest

from tray_hub.models import (
    Device,
    DeviceKind,
    DeviceObservation,
    DeviceStatus,
    apply_observation,
    clean_percent,
    expire_sleeping,
    is_connected,
    is_rotatable,
    is_urgent,
    mark_absent,
)


def observation(**overrides):
    values = {
        "id": "mouse:test",
        "name": "测试鼠标",
        "kind": DeviceKind.MOUSE,
        "percent": 85,
        "charging": False,
        "transport": "2.4G 接收器",
        "present": True,
        "note": "",
    }
    values.update(overrides)
    return DeviceObservation(**values)


class ObservationTests(unittest.TestCase):
    def test_fresh_reading_becomes_online(self):
        device = apply_observation(None, observation(), now=100.0)
        self.assertEqual(device.status, DeviceStatus.ONLINE)
        self.assertEqual(device.percent, 85)
        self.assertFalse(device.charging)
        self.assertEqual(device.updated_at, 100.0)
        self.assertEqual(device.last_seen, 100.0)
        self.assertTrue(is_connected(device))
        self.assertTrue(is_rotatable(device))

    def test_sleep_keeps_old_percentage_and_does_not_refresh_last_seen(self):
        online = apply_observation(None, observation(), now=100.0)
        sleeping = apply_observation(
            online,
            observation(percent=None, charging=None, note="休眠"),
            now=160.0,
            offline_after_seconds=600,
        )
        self.assertEqual(sleeping.status, DeviceStatus.SLEEPING)
        self.assertEqual(sleeping.percent, 85)
        self.assertEqual(sleeping.updated_at, 100.0)
        self.assertEqual(sleeping.last_seen, 100.0)
        self.assertEqual(sleeping.note, "休眠")
        self.assertTrue(is_rotatable(sleeping))

    def test_sleep_past_threshold_is_offline_when_expired(self):
        online = apply_observation(None, observation(), now=100.0)
        sleeping = apply_observation(
            online,
            observation(percent=None, note="休眠"),
            now=200.0,
            offline_after_seconds=600,
        )
        self.assertEqual(sleeping.status, DeviceStatus.SLEEPING)
        expired = expire_sleeping(sleeping, now=701.0, offline_after_seconds=600)
        self.assertEqual(expired.status, DeviceStatus.OFFLINE)
        self.assertEqual(expired.percent, 85)  # last known value is retained
        self.assertFalse(is_rotatable(expired))
        self.assertFalse(is_connected(expired))

    def test_expiry_at_exact_threshold_is_not_offline_yet(self):
        online = apply_observation(None, observation(), now=100.0)
        sleeping = expire_sleeping(online, now=700.0, offline_after_seconds=600)
        self.assertEqual(sleeping.status, DeviceStatus.ONLINE)

    def test_present_without_any_previous_reading_is_offline_not_a_ghost(self):
        device = apply_observation(None, observation(percent=None, note="休眠"), now=100.0)
        self.assertEqual(device.status, DeviceStatus.OFFLINE)
        self.assertIsNone(device.percent)
        self.assertIsNone(device.last_seen)
        self.assertFalse(is_rotatable(device))

    def test_absent_device_is_offline_and_keeps_last_seen(self):
        online = apply_observation(None, observation(), now=100.0)
        absent = mark_absent(online, now=130.0)
        self.assertEqual(absent.status, DeviceStatus.OFFLINE)
        self.assertEqual(absent.percent, 85)
        self.assertEqual(absent.last_seen, 100.0)
        self.assertEqual(absent.updated_at, 100.0)
        self.assertIn("未检测到", absent.note)

    def test_urgent_requires_online_low_and_not_charging(self):
        low = apply_observation(None, observation(percent=15), now=100.0)
        self.assertTrue(is_urgent(low))
        charging = apply_observation(None, observation(percent=15, charging=True), now=100.0)
        self.assertFalse(is_urgent(charging))
        unknown = apply_observation(None, observation(percent=15, charging=None), now=100.0)
        self.assertTrue(is_urgent(unknown))
        okay = apply_observation(None, observation(percent=16), now=100.0)
        self.assertFalse(is_urgent(okay))
        sleeping = apply_observation(
            low, observation(percent=None, charging=False), now=110.0
        )
        self.assertFalse(is_urgent(sleeping))

    def test_percentage_validation(self):
        self.assertEqual(clean_percent(0), 0)
        self.assertEqual(clean_percent(100), 100)
        self.assertIsNone(clean_percent(101))
        self.assertIsNone(clean_percent(-1))
        self.assertIsNone(clean_percent(True))
        self.assertIsNone(clean_percent("85"))
        self.assertIsNone(clean_percent(None))

    def test_invalid_provider_percentage_is_treated_as_no_reading(self):
        online = apply_observation(None, observation(), now=100.0)
        device = apply_observation(online, observation(percent=500), now=110.0)
        self.assertEqual(device.status, DeviceStatus.SLEEPING)
        self.assertEqual(device.percent, 85)
        self.assertEqual(device.updated_at, 100.0)

    def test_online_only_clears_old_percentage_but_keeps_device_online(self):
        online = apply_observation(None, observation(), now=100.0)
        unknown = apply_observation(
            online,
            observation(
                percent=None,
                charging=None,
                note="HFP 不可用 / --",
                online_only=True,
            ),
            now=110.0,
        )
        self.assertEqual(unknown.status, DeviceStatus.ONLINE)
        self.assertIsNone(unknown.percent)
        self.assertEqual(unknown.updated_at, 100.0)
        self.assertEqual(unknown.last_seen, 100.0)
        self.assertEqual(unknown.note, "HFP 不可用 / --")
        self.assertFalse(is_rotatable(unknown))

    def test_kind_labels_badges_and_order(self):
        kinds = [
            DeviceKind.MOUSE,
            DeviceKind.KEYBOARD,
            DeviceKind.HEADSET,
            DeviceKind.GAMEPAD,
            DeviceKind.OTHER,
        ]
        self.assertEqual([kind.label for kind in kinds], ["鼠标", "键盘", "耳机", "手柄", "设备"])
        self.assertEqual([kind.badge for kind in kinds], ["M", "K", "H", "G", "?"])
        self.assertEqual(sorted(kinds, key=lambda kind: kind.order), kinds)


if __name__ == "__main__":
    unittest.main()
