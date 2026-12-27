"""Config, adaptive polling, persisted alert state and alert hysteresis."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tray_hub.models import Device, DeviceKind, DeviceStatus
from tray_hub.state import (
    AlertTracker,
    Config,
    NotifyState,
    PersistedState,
    evaluate_alerts,
    load_config,
    load_persisted,
    next_poll_seconds,
    save_config,
    save_persisted,
)


def make_device(
    device_id: str,
    percent: int | None,
    *,
    charging: bool | None = False,
    status: DeviceStatus = DeviceStatus.ONLINE,
) -> Device:
    return Device(
        id=device_id,
        name=device_id,
        kind=DeviceKind.MOUSE,
        percent=percent,
        charging=charging,
        transport="2.4G 接收器",
        updated_at=100.0,
        status=status,
        last_seen=100.0,
    )


class AlertTests(unittest.TestCase):
    def test_one_alert_per_threshold_with_hysteresis(self):
        state = NotifyState()
        seen = []
        for level, charging in (
            (70, False),
            (15, False),
            (14, False),
            (10, False),
            (8, False),
            (16, False),
            (17, False),
            (18, False),
            (15, False),
            (9, True),
            (9, False),
        ):
            state, events = evaluate_alerts(level, charging, state)
            seen.append([event.threshold for event in events])
        self.assertEqual(
            seen,
            [[], [15], [], [10], [], [], [], [], [15], [], [10]],
        )

    def test_alert_copy_uses_device_kind_and_name(self):
        state, events = evaluate_alerts(
            14,
            False,
            NotifyState(),
            "鼠标",
            "测试鼠标",
            "mouse:example",
        )
        self.assertTrue(state.notified_15)
        self.assertFalse(state.notified_10)
        event = events[0]
        self.assertEqual(event.threshold, 15)
        self.assertEqual(event.title, "鼠标电量偏低")
        self.assertIn("测试鼠标", event.message)
        self.assertEqual(event.device_id, "mouse:example")

    def test_charging_only_rearms_above_15(self):
        state = NotifyState(True, True)
        state, events = evaluate_alerts(15, True, state)
        self.assertEqual(events, [])
        self.assertTrue(state.notified_15)
        self.assertTrue(state.notified_10)
        state, events = evaluate_alerts(16, True, state)
        self.assertEqual(events, [])
        self.assertFalse(state.notified_15)
        self.assertFalse(state.notified_10)

    def test_unknown_keeps_state_and_emits_nothing(self):
        state = NotifyState(True, False)
        new_state, events = evaluate_alerts(None, None, state)
        self.assertEqual(new_state, state)
        self.assertEqual(events, [])

    def test_jump_straight_to_critical_only_fires_ten(self):
        state, events = evaluate_alerts(9, False, NotifyState())
        self.assertEqual([event.threshold for event in events], [10])
        self.assertTrue(state.notified_15)
        self.assertTrue(state.notified_10)

    def test_alert_tracker_keeps_separate_state_per_device(self):
        tracker = AlertTracker()
        mouse = make_device("mouse", 14)
        keyboard = make_device("keyboard", 9, charging=None)
        self.assertEqual([e.threshold for e in tracker.evaluate(mouse)], [15])
        self.assertEqual([e.threshold for e in tracker.evaluate(keyboard)], [10])
        self.assertEqual(tracker.evaluate(mouse), [])
        self.assertEqual(tracker.evaluate(keyboard), [])
        snapshot = tracker.snapshot()
        self.assertTrue(snapshot["mouse"].notified_15)
        self.assertFalse(snapshot["mouse"].notified_10)
        self.assertTrue(snapshot["keyboard"].notified_10)

    def test_alert_tracker_ignores_sleeping_and_offline_devices(self):
        tracker = AlertTracker()
        sleeping = make_device("mouse", 9, status=DeviceStatus.SLEEPING)
        offline = make_device("keyboard", 9, status=DeviceStatus.OFFLINE)
        self.assertEqual(tracker.evaluate(sleeping), [])
        self.assertEqual(tracker.evaluate(offline), [])
        self.assertEqual(tracker.snapshot(), {})

    def test_tracker_restores_persisted_state(self):
        tracker = AlertTracker({"mouse": NotifyState(True, False)})
        self.assertEqual(tracker.evaluate(make_device("mouse", 12)), [])
        self.assertEqual(tracker.evaluate(make_device("mouse", 9))[0].threshold, 10)

    def test_tracker_prunes_stale_persisted_device_keys(self):
        tracker = AlertTracker(
            {
                "legacy:split-keyboard": NotifyState(True, False),
                "current:mouse": NotifyState(False, True),
            }
        )
        self.assertTrue(tracker.prune({"current:mouse"}))
        self.assertEqual(set(tracker.snapshot()), {"current:mouse"})
        self.assertFalse(tracker.prune({"current:mouse"}))


class ConfigAndPollTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.gettempdir()) / f"hub_test_state_{os.getpid()}"
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_config_roundtrip_and_defaults(self):
        self.assertEqual(Config().rotation_seconds, 30)
        path = self.root / "config.json"
        config = Config(
            poll_seconds=60,
            rotation_seconds=60,
            rotation_enabled=True,
            rotation_paused=True,
            pinned_device="mouse:example",
            show_unrecognized_hid=True,
            show_unknown_usb_transport=True,
        )
        save_config(path, config)
        self.assertEqual(load_config(path), config)
        self.assertEqual(load_config(self.root / "missing.json"), Config())

    def test_config_invalid_and_legacy_values(self):
        bad = self.root / "bad.json"
        bad.write_text(json.dumps({"poll_seconds": 7}), encoding="utf-8")
        self.assertEqual(load_config(bad), Config())
        bad.write_text(
            json.dumps(
                {
                    "poll_seconds": 30,
                    "rotation_seconds": 9,
                    "rotation_enabled": "yes",
                    "rotation_paused": "yes",
                    "pinned_device": 42,
                    "sidebar_enabled": False,
                }
            ),
            encoding="utf-8",
        )
        self.assertEqual(load_config(bad), Config(poll_seconds=30))
        self.assertFalse(load_config(bad).rotation_enabled)
        # Pre-unified configs stored poll_minutes.  They are not reinterpreted
        # as seconds: the fallback timer starts at the new 45-second default.
        bad.write_text(json.dumps({"poll_minutes": 15}), encoding="utf-8")
        self.assertEqual(load_config(bad).poll_seconds, 45)
        # The old 3/4/5-second presets (including the previous 4s default)
        # fall back to the new 30-second default.
        for old_seconds in (3, 4, 5):
            with self.subTest(old_seconds=old_seconds):
                bad.write_text(
                    json.dumps({"rotation_seconds": old_seconds}), encoding="utf-8"
                )
                self.assertEqual(load_config(bad).rotation_seconds, 30)
        bad.write_text("{not json", encoding="utf-8")
        self.assertEqual(load_config(bad), Config())

    def test_config_accepts_long_poll_choices(self):
        path = self.root / "long-poll.json"
        for seconds in (300, 900, 1800, 3600):
            with self.subTest(seconds=seconds):
                path.write_text(
                    json.dumps({"poll_seconds": seconds}),
                    encoding="utf-8",
                )
                self.assertEqual(
                    load_config(path).poll_seconds,
                    seconds,
                )
        path.write_text(json.dumps({"poll_seconds": 120}), encoding="utf-8")
        self.assertEqual(load_config(path), Config())

    def test_all_new_rotation_intervals_roundtrip(self):
        path = self.root / "config.json"
        for seconds in (15, 30, 60, 300):
            with self.subTest(seconds=seconds):
                config = Config(rotation_seconds=seconds, rotation_enabled=True)
                save_config(path, config)
                self.assertEqual(load_config(path), config)

    def test_persisted_alert_state_roundtrip_and_validation(self):
        state = PersistedState(
            alerts={
                "mouse": NotifyState(True, False),
                "keyboard": NotifyState(False, True),
            }
        )
        path = self.root / "state.json"
        save_persisted(path, state)
        self.assertEqual(load_persisted(path), state)
        path.write_text(json.dumps({"alerts": {"mouse": {"notified_15": "yes"}}}), encoding="utf-8")
        self.assertEqual(
            load_persisted(path),
            PersistedState(alerts={"mouse": NotifyState()}),
        )
        path.write_text(json.dumps({"alerts": []}), encoding="utf-8")
        self.assertEqual(load_persisted(path), PersistedState())
        path.write_text("{bad", encoding="utf-8")
        self.assertEqual(load_persisted(path), PersistedState())

    def test_configured_poll_interval_is_authoritative(self):
        config = Config(poll_seconds=45)
        self.assertEqual(next_poll_seconds([make_device("a", 70)], config), 45)
        self.assertEqual(next_poll_seconds([make_device("a", 15)], config), 45)
        self.assertEqual(next_poll_seconds([make_device("a", 9)], config), 45)
        self.assertEqual(next_poll_seconds([], config), 45)
        self.assertEqual(
            next_poll_seconds([make_device("a", 70, status=DeviceStatus.SLEEPING)], config),
            45,
        )
        self.assertEqual(
            next_poll_seconds([make_device("a", 70, status=DeviceStatus.OFFLINE)], config),
            45,
        )
        self.assertEqual(
            next_poll_seconds([make_device("a", 9, charging=True)], Config(poll_seconds=60)),
            60,
        )
        self.assertEqual(
            next_poll_seconds(
                [make_device("a", 9, charging=None)],
                Config(poll_seconds=1800),
            ),
            1800,
        )
        self.assertEqual(
            next_poll_seconds(
                [make_device("a", 9, status=DeviceStatus.OFFLINE)],
                Config(poll_seconds=3600),
            ),
            3600,
        )


if __name__ == "__main__":
    unittest.main()
