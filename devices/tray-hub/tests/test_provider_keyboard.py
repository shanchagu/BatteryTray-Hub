"""Protocol and channel tests for the Compx 3554:FA09 BY battery reader."""

import unittest
from unittest.mock import patch

from providers import keyboard as battery
from providers.keyboard import (
    ASLEEP_NOTE,
    DEVICE_ID,
    DESCRIPTOR_NOTE,
    INCOMPLETE_NOTE,
    NO_DEVICE_NOTE,
    KeyboardBatteryReader,
    KeyboardProvider,
    Reading,
    build_query,
    parse_reply,
    supports_by_layout,
)
from tray_hub.models import DeviceKind

PATH = b"\\\\?\\HID#VID_3554&PID_FA09&MI_01&Col01#compx-ff02"

# Exact FF02:0002 descriptor read from the receiver on this machine.
DESCRIPTOR = bytes.fromhex(
    "06 02 ff 09 02 a1 01 85 13 09 02 15 00 26 ff 00 75 08 95 13 81 00 "
    "09 02 15 00 26 ff 00 75 08 95 13 91 00 c0"
)

ID_REPLY = bytes.fromhex(
    "13 05 01 00 0a 03 00 00 00 02 12 01 00 00 00 00 00 00 00 3b"
)
BAT_91 = bytes.fromhex(
    "13 4a 01 00 02 5b 01 00 00 00 00 00 00 00 00 00 00 00 00 bc"
)
BAT_100 = bytes.fromhex(
    "13 4a 01 00 02 64 01 00 00 00 00 00 00 00 00 00 00 00 00 c5"
)
BAT_ZERO = bytes.fromhex(
    "13 4a 01 00 02 00 01 00 00 00 00 00 00 00 00 00 00 00 00 61"
)


def info(page: int = 0xFF02, usage: int = 0x0002, path: bytes = PATH) -> dict:
    return {
        "vendor_id": 0x3554,
        "product_id": 0xFA09,
        "path": path,
        "usage_page": page,
        "usage": usage,
        "interface_number": 1,
        "product_string": "2.4G Wireless Receiver",
        "manufacturer_string": "Compx",
    }


class FakeHid:
    """Enough of hidapi for the reader's read-only BY exchange."""

    def __init__(self, devices, replies, descriptor=DESCRIPTOR):
        self.devices = devices
        self.replies = replies
        self.descriptor = descriptor
        self.opened = []
        self.sent = []
        self.queues = {}

    def enumerate(self, vid, pid):
        return [dict(item) for item in self.devices]

    def device(self):
        return FakeDevice(self)


class FakeDevice:
    def __init__(self, fake: FakeHid):
        self.fake = fake
        self.path = None

    def open_path(self, path):
        self.fake.opened.append(path)
        self.path = path

    def get_report_descriptor(self):
        return self.fake.descriptor

    def set_nonblocking(self, flag):
        pass

    def write(self, data):
        raw = bytes(data)
        self.fake.sent.append((self.path, raw))
        self.fake.queues.setdefault(self.path, []).extend(self.fake.replies)
        return len(raw)

    def read(self, length):
        queue = self.fake.queues.get(self.path, [])
        return queue.pop(0) if queue else b""

    def close(self):
        pass


class QueryTests(unittest.TestCase):
    def test_build_query_has_report_id_command_and_checksum(self):
        query = build_query()
        self.assertEqual(len(query), 20)
        self.assertEqual(query[:3], bytes([0x13, 0x4A, 0x01]))
        self.assertEqual(query[-1], 0x5E)
        self.assertEqual(query[-1], sum(query[:-1]) & 0xFF)

    def test_live_91_percent_frame_parses(self):
        reading = parse_reply(BAT_91)
        self.assertIsNotNone(reading)
        self.assertEqual(reading.percent, 91)
        self.assertIsNone(reading.charging)
        self.assertEqual(reading.channel, "2.4G 接收器")
        self.assertEqual(reading.note, "")

    def test_live_id_reply_is_not_a_battery_reading(self):
        self.assertIsNone(parse_reply(ID_REPLY))

    def test_zero_level_is_sleep_not_zero_percent(self):
        reading = parse_reply(BAT_ZERO)
        self.assertIsNone(reading.percent)
        self.assertEqual(reading.note, ASLEEP_NOTE)

    def test_echo_request_is_rejected(self):
        self.assertIsNone(parse_reply(build_query()))

    def test_bad_checksum_is_rejected(self):
        bad = bytearray(BAT_91)
        bad[-1] ^= 1
        self.assertIsNone(parse_reply(bytes(bad)))

    def test_unknown_command_or_truncated_frame_is_rejected(self):
        self.assertIsNone(parse_reply(BAT_91[:19]))
        bad = bytearray(BAT_91)
        bad[1] = 0x0A
        bad[-1] = sum(bad[:19]) & 0xFF
        self.assertIsNone(parse_reply(bytes(bad)))

    def test_19_byte_payload_without_report_id_is_accepted(self):
        reading = parse_reply(BAT_100[1:])
        self.assertIsNotNone(reading)
        self.assertEqual(reading.percent, 100)

    def test_descriptor_layout_guard(self):
        self.assertTrue(supports_by_layout(DESCRIPTOR))
        self.assertFalse(supports_by_layout(bytes.fromhex("05 01 09 06 a1 01 c0")))
        self.assertFalse(supports_by_layout(b""))


class ReaderTests(unittest.TestCase):
    def run_query(self, devices, replies, descriptor=DESCRIPTOR, timeout=0.05):
        fake = FakeHid(devices, replies, descriptor)
        reader = KeyboardBatteryReader()
        with patch.object(battery.hid, "enumerate", fake.enumerate), patch.object(
            battery.hid, "device", fake.device
        ):
            reading = reader.read_battery(timeout=timeout)
        return reading, fake

    def test_success_returns_percent_and_unknown_charging(self):
        reading, fake = self.run_query([info()], [BAT_91])
        self.assertEqual(reading.percent, 91)
        self.assertIsNone(reading.charging)
        self.assertEqual(reading.channel, "2.4G 接收器")
        self.assertEqual(reading.note, "")
        self.assertEqual(reading.raw, BAT_91)
        self.assertEqual(fake.opened, [PATH])
        self.assertEqual(fake.sent, [(PATH, build_query())])

    def test_silent_receiver_is_sleep_not_zero_percent(self):
        reading, fake = self.run_query([info()], [])
        self.assertIsNone(reading.percent)
        self.assertTrue(reading.connected)
        self.assertEqual(reading.note, ASLEEP_NOTE)
        self.assertEqual(fake.opened, [PATH])

    def test_echo_is_ignored_and_times_out_as_sleep(self):
        reading, fake = self.run_query([info()], [build_query()])
        self.assertIsNone(reading.percent)
        self.assertEqual(reading.note, ASLEEP_NOTE)

    def test_no_device(self):
        reading, fake = self.run_query([], [])
        self.assertIsNone(reading.percent)
        self.assertFalse(reading.connected)
        self.assertEqual(reading.channel, "")
        self.assertEqual(reading.note, NO_DEVICE_NOTE)
        self.assertEqual(fake.opened, [])

    def test_receiver_without_ff02_collection_is_incomplete(self):
        reading, fake = self.run_query([info(page=0x0001, usage=0x0006)], [])
        self.assertIsNone(reading.percent)
        self.assertTrue(reading.connected)
        self.assertEqual(reading.note, INCOMPLETE_NOTE)
        self.assertEqual(fake.opened, [])

    def test_wrong_report_layout_is_rejected_before_sending(self):
        reading, fake = self.run_query([info()], [], descriptor=b"\x05\x01\x09\x06")
        self.assertIsNone(reading.percent)
        self.assertEqual(reading.note, DESCRIPTOR_NOTE)
        self.assertEqual(fake.opened, [PATH])
        self.assertEqual(fake.sent, [])

    def test_signature_changes_when_receiver_moves_or_unplugs(self):
        fake = FakeHid([info()], [])
        reader = KeyboardBatteryReader()
        with patch.object(battery.hid, "enumerate", fake.enumerate):
            present = reader.channel_signature()
            fake.devices = [info(path=b"other-path")]
            moved = reader.channel_signature()
            fake.devices = []
            gone = reader.channel_signature()
        self.assertEqual(present, ((0xFA09, PATH),))
        self.assertEqual(moved, ((0xFA09, b"other-path"),))
        self.assertEqual(gone, ())


class ProviderAdapterTests(unittest.TestCase):
    def test_provider_maps_online_reading_and_unknown_charging(self):
        class FakeReader:
            def read_battery(self):
                return Reading(91, None, True, BAT_91, "", "2.4G 接收器")

        provider = KeyboardProvider(reader=FakeReader())
        observations = provider.poll(1000.0)
        self.assertEqual(len(observations), 1)
        obs = observations[0]
        self.assertEqual(obs.id, DEVICE_ID)
        self.assertEqual(obs.kind, DeviceKind.KEYBOARD)
        self.assertEqual(obs.percent, 91)
        self.assertIsNone(obs.charging)
        self.assertEqual(obs.transport, "2.4G 接收器")
        self.assertTrue(obs.present)
        self.assertEqual(provider.id, "keyboard")

    def test_silent_receiver_is_present_but_has_no_percentage(self):
        class FakeReader:
            def read_battery(self):
                return Reading(None, None, True, note=ASLEEP_NOTE, channel="2.4G 接收器")

        provider = KeyboardProvider(reader=FakeReader())
        obs = provider.poll(1000.0)[0]
        self.assertTrue(obs.present)
        self.assertIsNone(obs.percent)
        self.assertEqual(obs.note, ASLEEP_NOTE)

    def test_unplugged_receiver_is_not_present(self):
        class FakeReader:
            def read_battery(self):
                return Reading(None, None, False, note=NO_DEVICE_NOTE)

        provider = KeyboardProvider(reader=FakeReader())
        obs = provider.poll(1000.0)[0]
        self.assertFalse(obs.present)
        self.assertEqual(obs.note, NO_DEVICE_NOTE)
        self.assertEqual(obs.transport, "2.4G 接收器")


if __name__ == "__main__":
    unittest.main()
