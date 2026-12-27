"""Integration tests for DeviceHub, fake providers and the state machine."""

import unittest

from providers.base import ProviderInfo
from tray_hub.hub import DeviceHub
from tray_hub.models import DeviceKind, DeviceObservation, DeviceStatus
from tray_hub.state import Config, NotifyState


def mouse(percent=85, *, present=True, charging=False, note=""):
    return DeviceObservation(
        id="fake:mouse",
        name="测试鼠标",
        kind=DeviceKind.MOUSE,
        percent=percent,
        charging=charging,
        transport="2.4G 接收器",
        present=present,
        note=note,
    )


def keyboard(percent=80, *, present=True, charging=None, note=""):
    return DeviceObservation(
        id="fake:keyboard",
        name="测试键盘",
        kind=DeviceKind.KEYBOARD,
        percent=percent,
        charging=charging,
        transport="2.4G 接收器",
        present=present,
        note=note,
    )


class FakeProvider:
    id = "fake"
    info = ProviderInfo("fake", "测试采集器")

    def __init__(self, observations=None, *, fail=False):
        self.observations = list(observations or [])
        self.fail = fail
        self.calls = []
        self.poll_intervals = []

    def poll(self, now):
        self.calls.append(now)
        if self.fail:
            raise RuntimeError("simulated HID failure")
        return list(self.observations)

    def topology_signature(self):
        return tuple((obs.id, obs.present) for obs in self.observations)

    def set_poll_interval(self, seconds, now=None):
        self.poll_intervals.append((seconds, now))


class HubPollingTests(unittest.TestCase):
    def test_poll_sets_device_fields_scheduler_and_poll_timer(self):
        provider = FakeProvider([mouse(85), keyboard(12)])
        hub = DeviceHub([provider], Config(poll_seconds=45))
        events = hub.poll_all(1000.0)
        self.assertEqual(provider.calls, [1000.0])
        self.assertEqual(hub.active_count(), 2)
        self.assertEqual(hub.online_count(), 2)
        self.assertEqual(hub.current_device().id, "fake:keyboard")
        self.assertEqual(hub.scheduler.active_ids, ("fake:keyboard", "fake:mouse"))
        self.assertEqual(hub.next_poll_at, 1000.0 + 45)
        # Lowest-battery focus is steady: the next wake is the poll timer.
        self.assertEqual(hub.next_due(1000.0), 1045.0)
        self.assertEqual([event.threshold for event in events], [15])
        self.assertEqual(hub.alert_snapshot()["fake:keyboard"], NotifyState(True, False))
        self.assertEqual(hub.get_device("fake:mouse").status, DeviceStatus.ONLINE)
        # Turning on rotation explicitly restores the urgent long-dwell timer.
        hub.set_rotation_enabled(True, 1000.0)
        # The scheduler's urgent dwell is independent of the battery-query
        # interval; here the 45-second poll timer is still the earlier wake.
        self.assertEqual(hub.next_due(1000.0), 1045.0)

    def test_second_poll_updates_values_and_rearms_after_recovery(self):
        provider = FakeProvider([mouse(85), keyboard(12)])
        hub = DeviceHub([provider], Config(poll_seconds=45))
        hub.poll_all(1000.0)
        provider.observations = [mouse(80), keyboard(80)]
        events = hub.poll_all(1400.0)
        self.assertEqual(events, [])
        self.assertEqual(hub.get_device("fake:mouse").percent, 80)
        self.assertEqual(hub.get_device("fake:keyboard").percent, 80)
        self.assertEqual(hub.next_poll_at, 1400.0 + 45)
        self.assertEqual(hub.alert_snapshot()["fake:keyboard"], NotifyState())

    def test_sleeping_keeps_last_value_then_expiry_removes_from_rotation(self):
        provider = FakeProvider([mouse(85), keyboard(12)])
        hub = DeviceHub(
            [provider],
            Config(poll_seconds=45),
            offline_after_seconds=600,
        )
        hub.poll_all(1000.0)
        all_keys = hub.alert_snapshot()["fake:keyboard"]
        # The current device (keyboard) goes to sleep; old data is retained.
        provider.observations = [mouse(84), keyboard(None, note="键盘休眠")]
        hub.poll_all(1010.0)
        sleeping = hub.get_device("fake:keyboard")
        self.assertEqual(sleeping.status, DeviceStatus.SLEEPING)
        self.assertEqual(sleeping.percent, 12)
        self.assertEqual(sleeping.updated_at, 1000.0)
        self.assertEqual(hub.active_count(), 2)
        self.assertEqual(hub.next_poll_at, 1010.0 + 45)
        # At forty seconds past 1000 the sleep is still inside the threshold.
        self.assertFalse(hub.expire(1599.0))
        self.assertEqual(hub.get_device("fake:keyboard").status, DeviceStatus.SLEEPING)
        # The scheduler's next wake includes the exact expiry deadline.
        self.assertLessEqual(hub.next_due(1599.0), 1600.0)
        # Just past ten minutes it is offline, removed from rotation and grey.
        self.assertTrue(hub.expire(1600.01))
        expired = hub.get_device("fake:keyboard")
        self.assertEqual(expired.status, DeviceStatus.OFFLINE)
        self.assertEqual(expired.percent, 12)
        self.assertEqual(hub.active_count(), 1)
        self.assertEqual(hub.current_device().id, "fake:mouse")
        self.assertEqual(hub.alert_snapshot()["fake:keyboard"], all_keys)

    def test_fresh_reading_brings_sleeping_device_back_and_resets_dwell(self):
        provider = FakeProvider([mouse(85), keyboard(80)])
        hub = DeviceHub([provider])
        hub.poll_all(1000.0)
        provider.observations = [mouse(85), keyboard(None, note="休眠")]
        hub.poll_all(1004.0)
        # Keyboard's cached 80 % is still the lowest reading, but it is stale.
        self.assertEqual(hub.current_device().id, "fake:keyboard")
        self.assertEqual(hub.get_device("fake:keyboard").status, DeviceStatus.SLEEPING)
        provider.observations = [mouse(85), keyboard(79)]
        hub.poll_all(1008.0)
        self.assertEqual(hub.get_device("fake:keyboard").status, DeviceStatus.ONLINE)
        self.assertEqual(hub.get_device("fake:keyboard").percent, 79)
        self.assertEqual(hub.active_count(), 2)

    def test_absent_observation_marks_offline(self):
        provider = FakeProvider([mouse(85), keyboard(80)])
        hub = DeviceHub([provider])
        hub.poll_all(1000.0)
        provider.observations = [mouse(85)]
        hub.poll_all(1010.0)
        absent = hub.get_device("fake:keyboard")
        self.assertEqual(absent.status, DeviceStatus.OFFLINE)
        self.assertIn("未检测到", absent.note)
        self.assertEqual(hub.active_count(), 1)

    def test_present_false_marks_offline_immediately(self):
        provider = FakeProvider([mouse(85), keyboard(80)])
        hub = DeviceHub([provider])
        hub.poll_all(1000.0)
        provider.observations = [mouse(None, present=False, note="拔掉了")]
        hub.poll_all(1001.0)
        device = hub.get_device("fake:mouse")
        self.assertEqual(device.status, DeviceStatus.OFFLINE)
        self.assertIsNone(hub.current_device())
        self.assertEqual(hub.online_count(), 0)

    def test_provider_exception_is_isolated_and_marks_its_devices_offline(self):
        provider = FakeProvider([mouse(85), keyboard(80)])
        hub = DeviceHub([provider])
        hub.poll_all(1000.0)
        provider.fail = True
        hub.poll_all(1100.0)
        mouse_device = hub.get_device("fake:mouse")
        self.assertEqual(mouse_device.status, DeviceStatus.OFFLINE)
        self.assertIn("采集器异常", mouse_device.note)
        self.assertEqual(hub.active_count(), 0)
        self.assertIsNone(hub.current_device())
        provider.fail = False
        provider.observations = [mouse(83)]
        hub.poll_all(1200.0)
        self.assertEqual(hub.get_device("fake:mouse").status, DeviceStatus.ONLINE)
        self.assertEqual(hub.get_device("fake:mouse").percent, 83)

    def test_malformed_observation_is_ignored(self):
        provider = FakeProvider([mouse(85), object()])
        hub = DeviceHub([provider])
        hub.poll_all(1000.0)
        self.assertEqual([d.id for d in hub.snapshot()], ["fake:mouse"])

    def test_two_providers_are_combined(self):
        class SecondProvider:
            id = "second"
            info = ProviderInfo("second", "第二个采集器")

            def poll(self, now):
                return [
                    DeviceObservation(
                        id="second:headset",
                        name="蓝牙耳机",
                        kind=DeviceKind.HEADSET,
                        percent=65,
                        charging=None,
                        transport="蓝牙",
                        present=True,
                    )
                ]

            def topology_signature(self):
                return (("headset",),)

        hub = DeviceHub([FakeProvider([mouse(85)]), SecondProvider()])
        hub.poll_all(1000.0)
        self.assertEqual(
            [d.id for d in hub.snapshot()],
            ["fake:mouse", "second:headset"],
        )
        self.assertEqual(hub.active_count(), 2)
        self.assertEqual(hub.current_device().id, "second:headset")
        self.assertEqual(hub.next_poll_at, 1000.0 + 45)

    def test_initial_empty_hub_uses_configured_interval(self):
        hub = DeviceHub([FakeProvider([])])
        hub.poll_all(1000.0)
        self.assertEqual(hub.next_poll_at, 1000.0 + 45)
        self.assertIsNone(hub.current_device())


class HubControlTests(unittest.TestCase):
    def setUp(self):
        self.provider = FakeProvider([mouse(85), keyboard(80)])
        self.hub = DeviceHub([self.provider], Config(poll_seconds=45))
        self.hub.poll_all(1000.0)

    def test_pause_and_resume(self):
        self.hub.set_rotation_enabled(True, 1000.0)
        self.hub.set_rotation_paused(True, 1001.0)
        self.assertTrue(self.hub.config.rotation_paused)
        self.hub.tick_rotation(2000.0)
        self.assertEqual(self.hub.current_device().id, "fake:keyboard")
        self.assertFalse(self.hub.toggle_rotation_paused(2001.0))
        self.assertFalse(self.hub.config.rotation_paused)
        self.hub.tick_rotation(2030.9)
        self.assertEqual(self.hub.current_device().id, "fake:keyboard")
        self.hub.tick_rotation(2031.0)
        self.assertEqual(self.hub.current_device().id, "fake:mouse")

    def test_pin_and_unpin_update_config(self):
        self.assertEqual(self.hub.current_device().id, "fake:keyboard")
        self.assertTrue(self.hub.set_pinned("fake:mouse", 1001.0))
        self.assertEqual(self.hub.config.pinned_device, "fake:mouse")
        self.assertEqual(self.hub.current_device().id, "fake:mouse")
        self.hub.tick_rotation(5000.0)
        self.assertEqual(self.hub.current_device().id, "fake:mouse")
        self.assertFalse(self.hub.set_pinned("no-such-device", 5001.0))
        self.assertEqual(self.hub.config.pinned_device, "fake:mouse")
        self.assertTrue(self.hub.toggle_pinned("fake:mouse", 5002.0))
        self.assertIsNone(self.hub.config.pinned_device)
        self.assertEqual(self.hub.current_device().id, "fake:keyboard")
        self.hub.tick_rotation(5006.0)
        self.assertEqual(self.hub.current_device().id, "fake:keyboard")

    def test_poll_interval_change_wakes_immediately(self):
        self.hub.set_poll_seconds(1800, now=1001.0)
        self.assertEqual(self.hub.config.poll_seconds, 1800)
        self.assertEqual(self.hub.next_poll_at, 0.0)
        self.assertEqual(
            self.provider.poll_intervals,
            [(1800, 1001.0)],
        )
        with self.assertRaises(ValueError):
            self.hub.set_poll_seconds(7)

    def test_rotation_interval_validates_and_updates(self):
        self.hub.set_rotation_seconds(60, 1001.0)
        self.assertEqual(self.hub.config.rotation_seconds, 60)
        self.assertEqual(self.hub.scheduler.interval_seconds, 60.0)
        with self.assertRaises(ValueError):
            self.hub.set_rotation_seconds(9, 1002.0)

    def test_persisted_pin_is_released_when_device_never_appears(self):
        provider = FakeProvider([mouse(85)])
        hub = DeviceHub([provider], Config(pinned_device="ghost"))
        hub.poll_all(1000.0)
        self.assertEqual(hub.scheduler.current_id, None)
        self.assertTrue(hub.release_missing_pin())
        self.assertIsNone(hub.config.pinned_device)
        self.assertEqual(hub.current_device().id, "fake:mouse")
        self.assertFalse(hub.release_missing_pin())

    def test_pin_survives_a_poll_where_the_known_device_is_offline(self):
        self.assertTrue(self.hub.set_pinned("fake:keyboard", 1001.0))
        self.provider.observations = [
            mouse(85),
            keyboard(None, present=False, note="拔掉了"),
        ]
        self.hub.poll_all(1002.0)
        self.assertEqual(self.hub.config.pinned_device, "fake:keyboard")
        self.assertIsNone(self.hub.current_device())
        self.assertFalse(self.hub.release_missing_pin())
        self.provider.observations = [mouse(85), keyboard(81)]
        self.hub.poll_all(1004.0)
        self.assertEqual(self.hub.current_device().id, "fake:keyboard")


if __name__ == "__main__":
    unittest.main()
