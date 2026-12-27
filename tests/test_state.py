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
        state, events = evaluate_alerts(9, False, NotifyState())
        self.assertEqual([event.threshold for event in events], [10])
        self.assertTrue(state.notified_15)
        self.assertTrue(state.notified_10)


class ConfigTests(unittest.TestCase):
    def test_interval_logic(self):
        self.assertEqual(next_poll_seconds(70, Config(30)), 1800)
        self.assertEqual(next_poll_seconds(20, Config(30)), 300)
        self.assertEqual(next_poll_seconds(20, Config(10)), 300)
        self.assertEqual(next_poll_seconds(None, Config(30)), 600)
        self.assertEqual(next_poll_seconds(70, Config(10)), 600)
        self.assertEqual(next_poll_seconds(70, Config(60)), 3600)

    def test_roundtrip_and_invalid_values(self):
        # Create the directory explicitly: in some restricted Windows sessions
        # Python's 0o700 mkdtemp directory cannot be written to afterwards.
        root = Path(tempfile.gettempdir()) / f"mbt_test_state_{os.getpid()}"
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
            state = PersistedState(True, False, 14, False, 1234.5, 1)
            save_persisted(root / "state.json", state)
            self.assertEqual(load_persisted(root / "state.json"), state)
            bad.write_text("{not json", encoding="utf-8")
            self.assertEqual(load_persisted(bad), PersistedState())
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
