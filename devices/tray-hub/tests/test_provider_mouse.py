"""Channel selection tests for the receiver / USB wired HID nodes."""

import unittest
from unittest.mock import patch

from providers import mouse as battery
from providers.mouse import (
    DEVICE_ID,
    NO_DEVICE_NOTE,
    RECEIVER_PID,
    WIRED_FALLBACK_NOTE,
    WIRED_PID,
    BloodyBatteryReader,
    MouseProvider,
    Reading,
)
from tray_hub.models import DeviceKind

R_CMD = b"\\\\?\\HID#VID_1956&PID_3031&MI_02#receiver-cmd"
R_IN = b"\\\\?\\HID#VID_1956&PID_3031&MI_01#receiver-in"
W_CMD = b"\\\\?\\HID#VID_1956&PID_3065&MI_02#wired-cmd"
W_IN = b"\\\\?\\HID#VID_1956&PID_3065&MI_01#wired-in"

RECEIVER_70 = bytes.fromhex("06 56 46 00 00 00 00 00")
WIRED_85_CHARGING = bytes.fromhex("06 56 55 01 00 00 00 00")
DOCK_ACTIVE = bytes.fromhex("06 58 01 00 00 00 00 00")
KEEPALIVE = bytes.fromhex("06 55 00 00 00 00 00 00")


def info(pid: int, page: int, path: bytes, interface: int = 1) -> dict:
    return {
        "vendor_id": 0x1956,
        "product_id": pid,
        "path": path,
        "usage_page": page,
        "usage": 0x0001,
        "interface_number": interface,
        "product_string": "Wired Gaming Mouse",
        "manufacturer_string": "PIXART",
    }


def channel_infos(pid: int, cmd: bytes, inp: bytes) -> list[dict]:
    return [
        info(pid, 0x0001, inp + b"/mouse"),
        info(pid, 0xFF00, inp + b"/vendor"),
        info(pid, 0xFF01, inp),
        info(pid, 0xFF02, cmd, interface=2),
    ]


class FakeHid:
    """Enough of hidapi for the reader's read-only status query."""

    def __init__(self, devices, replies):
        self.devices = devices
        self.replies = replies
        self.opened = []
        self.sent = []
        self.queues = {}

    def enumerate(self, vid, pid):
        return [dict(item) for item in self.devices.get(pid, [])]

    def device(self):
        return FakeDevice(self)


class FakeDevice:
    def __init__(self, fake: FakeHid):
        self.fake = fake
        self.path = None

    def open_path(self, path):
        self.fake.opened.append(path)
        self.path = path

    def set_nonblocking(self, flag):
        pass

    def read(self, length):
        queue = self.fake.queues.get(self.path, [])
        return queue.pop(0) if queue else b""

    def send_feature_report(self, data):
        raw = bytes(data)
        self.fake.sent.append((self.path, raw))
        reply = self.fake.replies.get(self.path)
        if reply is not None:
            in_path, frames = reply
            self.fake.queues.setdefault(in_path, []).extend(frames)
        return len(raw)

    def close(self):
        pass


class ChannelSelectionTests(unittest.TestCase):
    def run_query(self, devices, replies, timeout=0.05):
        fake = FakeHid(devices, replies)
        reader = BloodyBatteryReader()
        with patch.object(battery.hid, "enumerate", fake.enumerate), patch.object(
            battery.hid, "device", fake.device
        ):
            reading = reader.read_battery(timeout=timeout)
        return reading, fake

    def test_receiver_remains_the_fallback_when_no_cable_is_present(self):
        reading, fake = self.run_query(
            {RECEIVER_PID: channel_infos(RECEIVER_PID, R_CMD, R_IN)},
            {R_CMD: (R_IN, [RECEIVER_70])},
        )
        self.assertEqual(reading.percent, 70)
        self.assertFalse(reading.charging)
        self.assertEqual(reading.channel, "2.4G 接收器")
        self.assertEqual(reading.note, "")
        self.assertEqual(fake.opened, [R_CMD, R_IN])

    def test_wired_is_preferred_and_receiver_is_not_polled(self):
        devices = {
            RECEIVER_PID: channel_infos(RECEIVER_PID, R_CMD, R_IN),
            WIRED_PID: channel_infos(WIRED_PID, W_CMD, W_IN),
        }
        replies = {
            W_CMD: (W_IN, [WIRED_85_CHARGING, DOCK_ACTIVE]),
            R_CMD: (R_IN, [RECEIVER_70]),
        }
        reading, fake = self.run_query(devices, replies)
        self.assertEqual(reading.percent, 85)
        self.assertTrue(reading.charging)
        self.assertEqual(reading.channel, "USB 有线")
        self.assertEqual(reading.note, "")
        self.assertEqual(fake.opened, [W_CMD, W_IN])
        self.assertNotIn(R_CMD, [path for path, _ in fake.sent])
        self.assertNotIn(R_IN, fake.opened)

    def test_wired_with_only_keepalive_and_dock_uses_charging_fallback(self):
        reading, fake = self.run_query(
            {WIRED_PID: channel_infos(WIRED_PID, W_CMD, W_IN)},
            {W_CMD: (W_IN, [DOCK_ACTIVE, KEEPALIVE])},
        )
        self.assertIsNone(reading.percent)
        self.assertTrue(reading.charging)
        self.assertTrue(reading.connected)
        self.assertEqual(reading.channel, "USB 有线")
        self.assertEqual(reading.note, WIRED_FALLBACK_NOTE)

    def test_wired_present_but_silent_does_not_fall_back_to_receiver(self):
        devices = {
            RECEIVER_PID: channel_infos(RECEIVER_PID, R_CMD, R_IN),
            WIRED_PID: channel_infos(WIRED_PID, W_CMD, W_IN),
        }
        replies = {R_CMD: (R_IN, [RECEIVER_70])}
        reading, fake = self.run_query(devices, replies)
        self.assertIsNone(reading.percent)
        self.assertTrue(reading.charging)
        self.assertTrue(reading.connected)
        self.assertEqual(reading.channel, "USB 有线")
        self.assertEqual(reading.note, WIRED_FALLBACK_NOTE)
        self.assertEqual(fake.opened, [W_CMD, W_IN])
        self.assertNotIn(R_CMD, fake.opened)

    def test_wired_node_without_the_protocol_interfaces_uses_fallback(self):
        devices = {
            WIRED_PID: [
                info(WIRED_PID, 0x0001, W_IN + b"/mouse"),
                info(WIRED_PID, 0x000C, W_IN + b"/consumer"),
            ]
        }
        reading, fake = self.run_query(devices, {})
        self.assertIsNone(reading.percent)
        self.assertTrue(reading.charging)
        self.assertTrue(reading.connected)
        self.assertEqual(reading.channel, "USB 有线")
        self.assertEqual(reading.note, WIRED_FALLBACK_NOTE)
        self.assertEqual(fake.opened, [])

    def test_receiver_without_protocol_interfaces_is_reported_as_incomplete(self):
        devices = {RECEIVER_PID: [info(RECEIVER_PID, 0xFF02, R_CMD, interface=2)]}
        reading, fake = self.run_query(devices, {})
        self.assertIsNone(reading.percent)
        self.assertTrue(reading.connected)
        self.assertEqual(reading.channel, "2.4G 接收器")
        self.assertEqual(reading.note, "接收器接口不完整")
        self.assertEqual(fake.opened, [])

    def test_no_supported_node(self):
        reading, fake = self.run_query({}, {})
        self.assertIsNone(reading.percent)
        self.assertFalse(reading.connected)
        self.assertEqual(reading.channel, "")
        self.assertEqual(reading.note, NO_DEVICE_NOTE)
        self.assertEqual(fake.opened, [])

    def test_signature_changes_when_cable_switches_the_active_node(self):
        fake = FakeHid(
            {RECEIVER_PID: channel_infos(RECEIVER_PID, R_CMD, R_IN)}, {}
        )
        reader = BloodyBatteryReader()
        with patch.object(battery.hid, "enumerate", fake.enumerate):
            receiver = reader.channel_signature()
            fake.devices = {WIRED_PID: channel_infos(WIRED_PID, W_CMD, W_IN)}
            wired = reader.channel_signature()
            fake.devices = {
                WIRED_PID: channel_infos(WIRED_PID, W_CMD, W_IN),
                RECEIVER_PID: channel_infos(RECEIVER_PID, R_CMD, R_IN),
            }
            both = reader.channel_signature()
        self.assertEqual(receiver, ((RECEIVER_PID, R_CMD, R_IN),))
        self.assertEqual(wired, ((WIRED_PID, W_CMD, W_IN),))
        self.assertEqual(both, ((WIRED_PID, W_CMD, W_IN), (RECEIVER_PID, R_CMD, R_IN)))


class ProviderAdapterTests(unittest.TestCase):
    def test_provider_maps_online_receiver_reading(self):
        class FakeReader:
            def read_model(self):
                return None

            def read_battery(self):
                return Reading(70, False, True, note="", channel="2.4G 接收器")

        provider = MouseProvider(reader=FakeReader())
        observations = provider.poll(1000.0)
        self.assertEqual(len(observations), 1)
        obs = observations[0]
        self.assertEqual(obs.id, DEVICE_ID)
        self.assertEqual(obs.kind, DeviceKind.MOUSE)
        self.assertEqual(obs.percent, 70)
        self.assertFalse(obs.charging)
        self.assertEqual(obs.transport, "2.4G 接收器")
        self.assertTrue(obs.present)
        self.assertEqual(provider.id, "mouse")

    def test_provider_default_name_and_model_refresh(self):
        class FakeReader:
            def __init__(self):
                self.model = None

            def read_model(self):
                return self.model

            def read_battery(self):
                return Reading(82, False, True, channel="2.4G 接收器")

        reader = FakeReader()
        provider = MouseProvider(reader=reader)
        self.assertEqual(provider.poll(1000.0)[0].name, "双飞燕无线鼠标")
        self.assertEqual(provider.name, "双飞燕无线鼠标")
        # A failed model read is throttled; a later successful read updates
        # the display name without needing to restart the tray.
        reader.model = battery.ModelInfo(1, True, "0102")
        provider.poll(1001.0)
        self.assertEqual(provider.name, "双飞燕无线鼠标")
        provider.poll(1600.0)
        self.assertEqual(provider.name, "双飞燕 RM65 Ultra 轻量化")
        self.assertEqual(provider.poll(9999.0)[0].name, "双飞燕 RM65 Ultra 轻量化")

    def test_unplugged_receiver_is_not_present(self):
        class FakeReader:
            def read_model(self):
                return None

            def read_battery(self):
                return Reading(None, None, False, note=NO_DEVICE_NOTE)

        provider = MouseProvider(reader=FakeReader())
        obs = provider.poll(1000.0)[0]
        self.assertFalse(obs.present)
        self.assertIsNone(obs.percent)
        self.assertEqual(obs.note, NO_DEVICE_NOTE)
        self.assertEqual(obs.transport, "2.4G / USB")


if __name__ == "__main__":
    unittest.main()
