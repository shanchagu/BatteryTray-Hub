"""The HID topology watcher wakes the worker only when the receiver node changes."""

import logging
import threading
import unittest

from app.main import TrayApp


class FakeStopEvent:
    def __init__(self, results):
        self.results = iter(results)
        self.wait_calls = []

    def wait(self, timeout):
        self.wait_calls.append(timeout)
        return next(self.results)


class FakeReader:
    def __init__(self, signatures):
        self.signatures = iter(signatures)
        self.calls = 0

    def channel_signature(self):
        self.calls += 1
        return next(self.signatures)


def make_watcher(signatures, stop_results):
    app = TrayApp.__new__(TrayApp)
    app.logger = logging.getLogger("kbt-test-watcher")
    app.reader = FakeReader(signatures)
    app.stop_event = FakeStopEvent(stop_results)
    app.wake_event = threading.Event()
    app.force_refresh = False
    return app


class WatcherTests(unittest.TestCase):
    def test_unplug_signature_change_forces_an_immediate_refresh(self):
        present = ((0xFA09, b"compx-ff02"),)
        replugged = ((0xFA09, b"compx-ff02-new"),)
        app = make_watcher([present, replugged, replugged], [False, False, False, True])
        app._watch_devices(present)
        self.assertTrue(app.force_refresh)
        self.assertTrue(app.wake_event.is_set())
        self.assertEqual(app.reader.calls, 3)
        self.assertEqual(app.stop_event.wait_calls, [2.0, 2.0, 2.0, 2.0])

    def test_unchanged_signature_does_not_force_refresh(self):
        present = ((0xFA09, b"compx-ff02"),)
        app = make_watcher([present], [False, True])
        app._watch_devices(present)
        self.assertFalse(app.force_refresh)
        self.assertFalse(app.wake_event.is_set())
        self.assertEqual(app.reader.calls, 1)


if __name__ == "__main__":
    unittest.main()
