"""Unified 2.4G HID channel: multi-receiver isolation, delay and cleanup."""

import unittest

from tray_hub.battery.hid_24g import (
    ACCESS_DENIED_NOTE,
    A4TechMouseHandler,
    CompxKeyboardHandler,
    Hid24GBatteryProvider,
    HidGroup,
    WindowsHidGroupResolver,
)
from tray_hub.battery.windows_pnp import PnpNode

A4_VID = 0x1956
A4_PID = 0x3031
A4_CMD_1 = b"\\\\?\\HID#VID_1956&PID_3031&MI_02#receiver-one"
A4_IN_1 = b"\\\\?\\HID#VID_1956&PID_3031&MI_01&Col05#receiver-one"
A4_CMD_2 = b"\\\\?\\HID#VID_1956&PID_3031&MI_02#receiver-two"
A4_IN_2 = b"\\\\?\\HID#VID_1956&PID_3031&MI_01&Col05#receiver-two"
COMPX_PATH = b"\\\\?\\HID#VID_3554&PID_FA09&MI_01&Col01#keyboard-ff02"

A4_74 = bytes.fromhex("06 56 4a 00 00 00 00 00")
A4_55 = bytes.fromhex("06 56 37 01 00 00 00 00")
COMPX_DESCRIPTOR = bytes.fromhex(
    "06 02 ff 09 02 a1 01 85 13 09 02 15 00 26 ff 00 75 08 95 13 81 00 "
    "09 02 15 00 26 ff 00 75 08 95 13 91 00 c0"
)
COMPX_BAT_91 = bytes.fromhex(
    "13 4a 01 00 02 5b 01 00 00 00 00 00 00 00 00 00 00 00 00 bc"
)


def info(vid, pid, usage_page, usage, path):
    return {
        "vendor_id": vid,
        "product_id": pid,
        "usage_page": usage_page,
        "usage": usage,
        "path": path,
        "product_string": "test",
    }


def a4_entries(cmd, inp, *, boot_only=False):
    entries = [info(A4_VID, A4_PID, 0xFF02, 1, cmd)]
    if not boot_only:
        entries.append(info(A4_VID, A4_PID, 0xFF01, 1, inp))
    return entries


class FakeResolver:
    def __init__(self, groups):
        self.groups = groups

    def resolve(self, entries):
        return {bytes(entry["path"]): self.groups[str(entry["path"])] for entry in entries}


class FakeDevice:
    def __init__(self, backend):
        self.backend = backend
        self.path = None

    def open_path(self, path):
        if path in self.backend.denied:
            raise OSError(13, "Access is denied")
        self.path = path

    def set_nonblocking(self, flag):
        pass

    def get_report_descriptor(self):
        return self.backend.descriptors.get(self.path, b"")

    def send_feature_report(self, data):
        raw = bytes(data)
        self.backend.feature_sent.append((self.path, raw))
        reply = self.backend.feature_replies.get(self.path)
        if reply is not None:
            in_path, frames = reply
            self.backend.queues.setdefault(in_path, []).extend(frames)
        return len(raw)

    def write(self, data):
        raw = bytes(data)
        self.backend.written.append((self.path, raw))
        self.backend.queues.setdefault(self.path, []).extend(
            self.backend.write_replies.get(self.path, [])
        )
        return len(raw)

    def read(self, length):
        queue = self.backend.queues.get(self.path, [])
        return queue.pop(0) if queue else b""

    def close(self):
        self.backend.closed += 1


class FakeBackend:
    def __init__(self, entries, feature_replies=None, write_replies=None):
        self.entries = list(entries)
        self.feature_replies = dict(feature_replies or {})
        self.write_replies = dict(write_replies or {})
        self.descriptors = {}
        self.denied = set()
        self.queues = {}
        self.feature_sent = []
        self.written = []
        self.closed = 0

    def enumerate_devices(self):
        return [dict(entry) for entry in self.entries]

    def open_device(self):
        return FakeDevice(self)


def provider(entries, groups, feature_replies=None, write_replies=None):
    backend = FakeBackend(entries, feature_replies, write_replies)
    return (
        Hid24GBatteryProvider(
            backend=backend,
            group_resolver=FakeResolver(groups),
            first_read_delay=2.0,
            fallback_interval=45.0,
            timeout=0.05,
        ),
        backend,
    )


class TwoReceiverTests(unittest.TestCase):
    def setUp(self):
        self.entries = a4_entries(A4_CMD_1, A4_IN_1) + a4_entries(A4_CMD_2, A4_IN_2)
        self.groups = {
            str(A4_CMD_1): "USB\\VID_1956&PID_3031\\PORT1",
            str(A4_IN_1): "USB\\VID_1956&PID_3031\\PORT1",
            str(A4_CMD_2): "USB\\VID_1956&PID_3031\\PORT2",
            str(A4_IN_2): "USB\\VID_1956&PID_3031\\PORT2",
        }
        self.provider, self.backend = provider(
            self.entries,
            self.groups,
            feature_replies={
                A4_CMD_1: (A4_IN_1, [A4_74]),
                A4_CMD_2: (A4_IN_2, [A4_55]),
            },
        )

    def test_two_identical_receivers_are_distinct_and_first_read_is_delayed(self):
        waiting = self.provider.poll(1000.0)
        self.assertEqual(len(waiting), 2)
        self.assertTrue(all(item.is_connected for item in waiting))
        self.assertTrue(all(item.battery_percent is None for item in waiting))
        self.assertEqual(self.backend.feature_sent, [])
        self.assertEqual(self.provider.next_due(1000.0), 1002.0)

        self.provider.poll(1001.999)
        self.assertEqual(self.backend.feature_sent, [])

        records = self.provider.poll(1002.0)
        self.assertEqual(len(records), 2)
        self.assertEqual(
            {item.device_key for item in records},
            {
                "hid24g:1956:3031:USB\\VID_1956&PID_3031\\PORT1",
                "hid24g:1956:3031:USB\\VID_1956&PID_3031\\PORT2",
            },
        )
        self.assertEqual(sorted(item.battery_percent for item in records), [55, 74])
        self.assertTrue(all(item.is_connected for item in records))
        self.assertTrue(all(item.source_node_id.startswith("\\\\?\\HID#") for item in records))
        # Both handles of both receivers were released.
        self.assertEqual(self.backend.closed, 4)
        self.assertEqual(self.provider.next_due(1002.0), 1047.0)

    def test_removing_one_receiver_clears_it_and_keeps_the_other(self):
        self.provider.poll(1000.0)
        self.provider.poll(1002.0)
        self.backend.entries = a4_entries(A4_CMD_2, A4_IN_2)
        records = self.provider.poll(1047.0)
        by_name = {item.device_key.rsplit("\\", 1)[-1]: item for item in records}
        removed = by_name["PORT1"]
        kept = by_name["PORT2"]
        self.assertFalse(removed.is_connected)
        self.assertIsNone(removed.battery_percent)
        self.assertIsNotNone(removed.last_updated_utc)
        self.assertIn("移除", removed.note)
        self.assertTrue(kept.is_connected)
        self.assertEqual(kept.battery_percent, 55)
        self.assertEqual(self.backend.closed, 6)

    def test_replugging_same_receiver_waits_for_firmware_again(self):
        self.provider.poll(1000.0)
        self.provider.poll(1002.0)
        removed = a4_entries(A4_CMD_1, A4_IN_1)
        self.backend.entries = a4_entries(A4_CMD_2, A4_IN_2)
        self.provider.poll(1047.0)
        self.backend.entries = removed + a4_entries(A4_CMD_2, A4_IN_2)
        waiting = self.provider.poll(1047.5)
        replugged = next(item for item in waiting if item.device_key.endswith("PORT1"))
        self.assertTrue(replugged.is_connected)
        self.assertIsNone(replugged.battery_percent)
        self.assertIn("等待首次读取", replugged.note)
        self.assertEqual(self.provider.next_due(1047.5), 1049.5)
        self.backend.feature_sent.clear()
        self.provider.poll(1049.499)
        self.assertEqual(self.backend.feature_sent, [])

    def test_access_denied_logs_and_keeps_only_online_state(self):
        self.provider.poll(1000.0)
        self.backend.denied.add(A4_CMD_2)
        records = self.provider.poll(1002.0)
        denied = next(item for item in records if item.device_key.endswith("PORT2"))
        self.assertTrue(denied.is_connected)
        self.assertIsNone(denied.battery_percent)
        self.assertEqual(denied.confidence.value, "low")
        self.assertIn("ERROR_ACCESS_DENIED", denied.note)
        self.assertEqual(denied.note, ACCESS_DENIED_NOTE)
        self.assertTrue(self.provider.next_due(1002.0) > 1002.0)

    def test_boot_only_receiver_is_not_matched(self):
        entry = info(A4_VID, A4_PID, 1, 6, A4_CMD_1)
        group = HidGroup("G1", A4_VID, A4_PID, (entry,))
        self.assertFalse(A4TechMouseHandler().match(group))


class HandlerProtocolTests(unittest.TestCase):
    def test_a4tech_handler_parses_receiver_notification(self):
        backend = FakeBackend(
            a4_entries(A4_CMD_1, A4_IN_1),
            feature_replies={A4_CMD_1: (A4_IN_1, [A4_55])},
        )
        group = HidGroup("G1", A4_VID, A4_PID, tuple(backend.entries))
        reading = A4TechMouseHandler().read(group, backend, 0.05)
        self.assertEqual(reading.percent, 55)
        self.assertTrue(reading.charging)
        self.assertEqual(reading.source_node_id, A4_CMD_1.decode("ascii"))

    def test_compx_handler_verifies_descriptor_and_parses_by_reply(self):
        entries = [info(0x3554, 0xFA09, 0xFF02, 2, COMPX_PATH)]
        backend = FakeBackend(entries, write_replies={COMPX_PATH: [COMPX_BAT_91]})
        backend.descriptors[COMPX_PATH] = COMPX_DESCRIPTOR
        group = HidGroup("G2", 0x3554, 0xFA09, tuple(entries))
        handler = CompxKeyboardHandler()
        reading = handler.read(group, backend, 0.05)
        self.assertEqual(reading.percent, 91)
        self.assertIsNone(reading.charging)
        self.assertEqual(reading.name, handler.default_name)
        self.assertEqual(backend.closed, 1)

        backend.descriptors[COMPX_PATH] = b""
        rejected = handler.read(group, backend, 0.05)
        self.assertIsNone(rejected.percent)
        self.assertIn("格式", rejected.note)


class PnpGroupingTests(unittest.TestCase):
    def test_interface_children_share_composite_usb_instance(self):
        parent = (
            "USB\\VID_1956&PID_3031&MI_02\\7&AAA&0&0002",
            "USB\\VID_1956&PID_3031\\6&USB_PORT_1&0&2",
            "USB\\ROOT_HUB30\\5&ROOT&0&0",
        )
        nodes = [
            PnpNode(
                "HID\\VID_1956&PID_3031&MI_02\\8&CMD",
                container_id="container-1",
                parent_chain=parent,
            ),
            PnpNode(
                "HID\\VID_1956&PID_3031&MI_01&COL05\\8&INPUT",
                container_id="container-1",
                parent_chain=parent,
            ),
        ]
        resolver = WindowsHidGroupResolver(enumerator=lambda: nodes)
        result = resolver.resolve(
            [
                {"path": b"\\\\?\\HID#VID_1956&PID_3031&MI_02#8&CMD#{guid}"},
                {"path": b"\\\\?\\HID#VID_1956&PID_3031&MI_01&Col05#8&INPUT#{guid}"},
            ]
        )
        self.assertEqual(len(set(result.values())), 1)
        self.assertEqual(next(iter(result.values())), "USB\\VID_1956&PID_3031\\6&USB_PORT_1&0&2")


if __name__ == "__main__":
    unittest.main()
