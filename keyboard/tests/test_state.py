import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from app.state import (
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


class AlertTests(unittest.TestCase):
    def test_one_alert_per_threshold_with_hysteresis(self):
        state = NotifyState()
        seen = []
        for level, charging in (
            (70, None),
            (15, None),
            (14, None),
            (10, None),
            (8, None),
            (16, None),
            (17, None),
            (18, None),
            (15, None),
            (9, None),
            (9, None),
        ):
            state, events = evaluate_alerts(level, charging, state)
            seen.append([event.threshold for event in events])
        self.assertEqual(
            seen,
            [[], [15], [], [10], [], [], [], [], [15], [10], []],
        )

    def test_charging_known_true_suppresses_alerts(self):
        state = NotifyState()
        state, events = evaluate_alerts(9, True, state)
        self.assertEqual(events, [])
        self.assertFalse(state.notified_15)
        self.assertFalse(state.notified_10)

    def test_charging_rearms_only_above_15(self):
        state = NotifyState(True, True)
        state, events = evaluate_alerts(15, True, state)
        self.assertEqual(events, [])
        self.assertTrue(state.notified_15)
        self.assertTrue(state.notified_10)
        state, events = evaluate_alerts(16, True, state)
        self.assertEqual(events, [])
        self.assertFalse(state.notified_15)
        self.assertFalse(state.notified_10)

    def test_unknown_keeps_state(self):
        state = NotifyState(True, False)
        new_state, events = evaluate_alerts(None, None, state)
        self.assertEqual(new_state, state)
        self.assertEqual(events, [])

    def test_jump_straight_to_critical(self):
        state, events = evaluate_alerts(9, None, NotifyState())
        self.assertEqual([event.threshold for event in events], [10])
        self.assertTrue(state.notified_15)
        self.assertTrue(state.notified_10)
        self.assertIn("键盘", events[0].title)

    def test_low_messages_say_keyboard(self):
        _, events = evaluate_alerts(15, None, NotifyState())
        self.assertEqual(events[0].title, "键盘电量偏低")
        self.assertIn("15%", events[0].message)
        _, events = evaluate_alerts(8, None, NotifyState())
        self.assertEqual(events[0].title, "键盘电量告急")


class ConfigTests(unittest.TestCase):
    def test_interval_logic(self):
        self.assertEqual(next_poll_seconds(70, Config(30)), 1800)
        self.assertEqual(next_poll_seconds(20, Config(30)), 300)
        self.assertEqual(next_poll_seconds(20, Config(10)), 300)
        self.assertEqual(next_poll_seconds(None, Config(30)), 120)
        self.assertEqual(next_poll_seconds(70, Config(10)), 600)
        self.assertEqual(next_poll_seconds(70, Config(60)), 3600)

    def test_roundtrip_and_invalid_values(self):
        # Create the directory explicitly: in some restricted Windows sessions
        # Python's 0o700 mkdtemp directory cannot be written to afterwards.
        root = Path(tempfile.gettempdir()) / f"kbt_test_state_{os.getpid()}"
        shutil.rmtree(root, ignore_errors=True)
        root.mkdir(parents=True)
        try:
            save_config(root / "config.json", Config(60))
            self.assertEqual(load_config(root / "config.json"), Config(60))
            self.assertEqual(load_config(root / "missing.json"), Config())
            (root / "legacy.json").write_text(
                json.dumps({"poll_minutes": 15, "sidebar_enabled": False}),
                encoding="utf-8",
            )
            self.assertEqual(load_config(root / "legacy.json"), Config(15))
            bad = root / "bad.json"
            bad.write_text(json.dumps({"poll_minutes": 7}), encoding="utf-8")
            self.assertEqual(load_config(bad), Config())
            state = PersistedState(True, False, 14, None, 1234.5)
            save_persisted(root / "state.json", state)
            self.assertEqual(load_persisted(root / "state.json"), state)
            bad.write_text("{not json", encoding="utf-8")
            self.assertEqual(load_persisted(bad), PersistedState())
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
