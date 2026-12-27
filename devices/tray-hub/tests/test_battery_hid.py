"""Generic HID engine driven only by external profiles; no vendor built-ins."""

import json
import tempfile
import unittest
from pathlib import Path

from tray_hub.battery.hid_24g import (
    ACCESS_DENIED_NOTE,
    Hid24GBatteryProvider,
    WindowsHidGroupResolver,
)
from tray_hub.battery.models import (
    BatteryConfidence,
    BatteryConnectionState,
    BatteryStatusReason,
    BatteryTransport,
)
from tray_hub.battery.profiles import ProfileStore
from tray_hub.battery.windows_pnp import PnpNode
from tray_hub.models import DeviceKind

VID = 0x1234
PID_RECEIVER = 0x0001
PID_FEATURE = 0x0002

CMD_1 = b"\\\\?\\HID#VID_1234&PID_0001&MI_02#receiver-one"
IN_1 = b"\\\\?\\HID#VID_1234&PID_0001&MI_01&Col05#receiver-one"
CMD_2 = b"\\\\?\\HID#VID_1234&PID_0001&MI_02#receiver-two"
IN_2 = b"\\\\?\\HID#VID_1234&PID_0001&MI_01&Col05#receiver-two"
FEATURE_PATH = b"\\\\?\\HID#VID_1234&PID_0002&MI_01#feature-node"

FRAME_74 = bytes.fromhex("06 56 4A 00 00 00 00 00")
FRAME_55 = bytes.fromhex("06 56 37 01 00 00 00 00")
FRAME_OUT_OF_RANGE = bytes.fromhex("06 56 C8 00 00 00 00 00")

RECEIVER_PROFILE = {
    "id": "test-receiver",
    "name": "Test 2.4G Mouse",
    "kind": "mouse",
    "vid": "0x1234",
    "pid": "0x0001",
    "usagePage": "0xFF01",
    "usage": "0x0001",
    "reportId": 0,
    "reportType": "input",
    "offset": 2,
    "mask": 255,
    "scale": 1,
    "min": 0,
    "max": 100,
    "signature": "06 56",
    "query": {
        "usagePage": "0xFF02",
        "usage": "0x0001",
        "reportType": "feature",
        "reportId": 0,
        "data": "AA BB CC",
    },
}

FEATURE_PROFILE = {
    "id": "test-feature",
    "name": "Test Feature Device",
    "kind": "other",
    "vid": "0x1234",
    "pid": "0x0002",
    "usagePage": "0xFF03",
    "usage": "0x0001",
    "reportId": 1,
    "reportType": "feature",
    "offset": 2,
    "mask": 127,
    "scale": 1,
    "min": 0,
    "max": 100,
    "signature": "12 34",
    "reportLength": 16,
}

COMBO_KEYBOARD_PROFILE = {
    "id": "test-combo-keyboard",
    "name": "Test Combo Keyboard",
    "kind": "keyboard",
    "vid": "0x1234",
    "pid": "0x0001",
    "usagePage": "0xFF02",
    "usage": "0x0002",
    "reportId": 1,
    "reportType": "feature",
    "offset": 2,
    "mask": 255,
    "scale": 1,
    "min": 0,
    "max": 100,
    "signature": "12 34",
    "reportLength": 16,
}


def info(vid, pid, usage_page, usage, path):
    return {
        "vendor_id": vid,
        "product_id": pid,
        "usage_page": usage_page,
        "usage": usage,
        "path": path,
        "product_string": "Test HID",
    }


def receiver_entries(cmd, inp, *, boot_only=False):
    entries = [info(VID, PID_RECEIVER, 0xFF02, 1, cmd)]
    if not boot_only:
        entries.append(info(VID, PID_RECEIVER, 0xFF01, 1, inp))
    return entries


def combo_receiver_entries():
    keyboard_path = b"\\\\?\\HID#VID_1234&PID_0001&MI_00#combo-keyboard"
    mouse_path = b"\\\\?\\HID#VID_1234&PID_0001&MI_01&Col01#combo-mouse"
    keyboard_vendor_path = b"\\\\?\\HID#VID_1234&PID_0001&MI_02#combo-keyboard-vendor"
    entries = [
        info(VID, PID_RECEIVER, 1, 6, keyboard_path),
        info(VID, PID_RECEIVER, 1, 2, mouse_path),
        info(VID, PID_RECEIVER, 0xFF01, 1, IN_1),
        info(VID, PID_RECEIVER, 0xFF02, 2, keyboard_vendor_path),
        info(VID, PID_RECEIVER, 0xFF02, 1, CMD_1),
    ]
    for entry in entries:
        entry["product_string"] = "2.4G Wireless Receiver"
    entries[0]["pnp_friendly_name"] = "HID Keyboard Device"
    entries[1]["pnp_friendly_name"] = "HID-compliant mouse"
    return entries, keyboard_vendor_path


class FakeResolver:
    def __init__(self, groups):
        self.groups = groups

    def resolve(self, entries):
        return {
            bytes(entry["path"]): self.groups[str(entry["path"])]
            for entry in entries
            if entry.get("path") is not None
            and str(entry["path"]) in self.groups
        }


class FakeDevice:
    def __init__(self, backend):
        self.backend = backend
        self.path = None

    def open_path(self, path):
        if path in self.backend.denied:
            error = OSError(13, "Access is denied")
            error.winerror = 5
            raise error
        self.path = path

    def set_nonblocking(self, flag):
        pass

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

    def get_feature_report(self, report_num, max_length):
        return self.backend.feature_reports.get((self.path, report_num), b"")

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
        self.feature_reports = {}
        self.denied = set()
        self.queues = {}
        self.feature_sent = []
        self.written = []
        self.closed = 0

    def enumerate_devices(self):
        return [dict(entry) for entry in self.entries]

    def open_device(self):
        return FakeDevice(self)


class HidTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.profiles_dir = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def write_profile(self, name="profile.json", profile=None):
        (self.profiles_dir / name).write_text(
            json.dumps(profile if profile is not None else RECEIVER_PROFILE),
            encoding="utf-8",
        )

    def make_provider(self, entries, groups, **kwargs):
        backend = FakeBackend(entries, **kwargs)
        provider = Hid24GBatteryProvider(
            backend=backend,
            group_resolver=FakeResolver(groups),
            profiles_dir=self.profiles_dir,
            first_read_delay=2.0,
            fallback_interval=45.0,
            timeout=0.05,
        )
        return provider, backend


class NoProfileFallbackTests(HidTestCase):
    def test_unknown_hid_is_still_connected_with_no_profile(self):
        entries = receiver_entries(CMD_1, IN_1)
        groups = {
            str(CMD_1): "USB\\VID_1234&PID_0001\\PORT1",
            str(IN_1): "USB\\VID_1234&PID_0001\\PORT1",
        }
        provider, backend = self.make_provider(entries, groups)
        records = provider.poll(1000.0)
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertIs(record.connection_state, BatteryConnectionState.Connected)
        self.assertIs(record.status_reason, BatteryStatusReason.NoProfile)
        self.assertIsNone(record.battery_percent)
        self.assertTrue(record.is_connected)
        self.assertEqual(record.note, "已连接（无电量协议）")
        self.assertEqual(record.display_name, "Test HID")
        self.assertEqual(backend.feature_sent, [])
        self.assertIsNone(provider.next_due(1000.0))

    def test_generic_usb_device_name_falls_back_to_role_friendly_name(self):
        path = b"\\\\?\\HID#VID_1234&PID_0009&MI_01#mouse-collection"
        entry = info(VID, 0x0009, 1, 2, path)
        entry["product_string"] = "USB DEVICE"
        entry["pnp_friendly_name"] = "HID-compliant mouse"
        provider, _ = self.make_provider(
            [entry],
            {str(path): "container:mouse-container"},
        )
        record = provider.poll(1000.0)[0]
        self.assertEqual(record.display_name, "HID-compliant mouse")
        self.assertIs(record.device_kind, DeviceKind.MOUSE)
        self.assertTrue(record.recognized)
        self.assertEqual(record.device_key, "hid24g:1234:0009:mouse")

    def test_non_peripheral_without_profile_is_flagged_unrecognized(self):
        path = b"\\\\?\\HID#VID_1234&PID_0010#microphone"
        entry = info(VID, 0x0010, 0xFF00, 1, path)
        entry["product_string"] = "CastMic G30"
        entry["pnp_friendly_name"] = "USB 输入设备"
        provider, _ = self.make_provider(
            [entry],
            {str(path): "container:mic-container"},
        )
        record = provider.poll(1000.0)[0]
        self.assertEqual(record.display_name, "CastMic G30")
        self.assertFalse(record.recognized)
        self.assertEqual(record.device_key, "hid24g:1234:0010:other")

    def test_keyboard_mouse_combo_receiver_is_recognized_as_keyboard(self):
        keyboard_path = b"\\\\?\\HID#VID_1234&PID_0020&MI_00#keyboard"
        mouse_path = b"\\\\?\\HID#VID_1234&PID_0020&MI_01#mouse"
        keyboard = info(VID, 0x0020, 1, 6, keyboard_path)
        mouse = info(VID, 0x0020, 1, 2, mouse_path)
        for entry, friendly in (
            (keyboard, "HID Keyboard Device"),
            (mouse, "HID-compliant mouse"),
        ):
            entry["product_string"] = "2.4G Wireless Receiver"
            entry["pnp_friendly_name"] = friendly
        provider, _ = self.make_provider(
            [keyboard, mouse],
            {
                str(keyboard_path): "container:combo",
                str(mouse_path): "container:combo",
            },
        )
        records = provider.poll(1000.0)
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertTrue(record.recognized)
        self.assertIsNone(record.battery_percent)
        self.assertIs(record.connection_state, BatteryConnectionState.Connected)
        self.assertIs(record.status_reason, BatteryStatusReason.NoProfile)
        self.assertIs(record.device_kind, DeviceKind.KEYBOARD)
        self.assertEqual(record.device_key, "hid24g:1234:0020:keyboard")
        self.assertFalse(record.session_key.endswith("#keyboard"))

    def test_keyboard_consumer_control_node_is_kept_as_fallback_role(self):
        keyboard_path = b"\\\\?\\HID#VID_1234&PID_0021&MI_00#keyboard"
        consumer_path = b"\\\\?\\HID#VID_1234&PID_0021&MI_01#consumer"
        keyboard = info(VID, 0x0021, 1, 6, keyboard_path)
        consumer = info(VID, 0x0021, 0x0C, 1, consumer_path)
        for entry in (keyboard, consumer):
            entry["product_string"] = "2.4G Wireless Receiver"
        provider, _ = self.make_provider(
            [keyboard, consumer],
            {
                str(keyboard_path): "container:keyboard-consumer",
                str(consumer_path): "container:keyboard-consumer",
            },
        )
        record = provider.poll(1000.0)[0]
        self.assertIs(record.device_kind, DeviceKind.KEYBOARD)
        self.assertTrue(record.recognized)
        self.assertIn(
            consumer_path.decode("ascii"),
            provider._states[next(iter(provider._states))].group.ChildDevicePaths,
        )

    def test_consumer_only_microphone_is_not_misclassified_as_keyboard(self):
        consumer_path = b"\\\\?\\HID#VID_1234&PID_0022&MI_00#mic-consumer"
        vendor_path = b"\\\\?\\HID#VID_1234&PID_0022&MI_01#mic-vendor"
        consumer = info(VID, 0x0022, 0x0C, 1, consumer_path)
        vendor = info(VID, 0x0022, 0xFF01, 4, vendor_path)
        for entry in (consumer, vendor):
            entry["product_string"] = "BOYA CastMic G30"
        provider, _ = self.make_provider(
            [consumer, vendor],
            {
                str(consumer_path): "container:mic",
                str(vendor_path): "container:mic",
            },
        )
        record = provider.poll(1000.0)[0]
        self.assertIs(record.device_kind, DeviceKind.OTHER)
        self.assertFalse(record.recognized)

    def test_consumer_only_receiver_falls_back_to_keyboard_role(self):
        consumer_path = b"\\\\?\\HID#VID_1234&PID_0026&MI_00#consumer"
        vendor_path = b"\\\\?\\HID#VID_1234&PID_0026&MI_01#vendor"
        consumer = info(VID, 0x0026, 0x0C, 1, consumer_path)
        vendor = info(VID, 0x0026, 0xFF02, 2, vendor_path)
        for entry in (consumer, vendor):
            entry["product_string"] = "2.4G Wireless Receiver"
        provider, _ = self.make_provider(
            [consumer, vendor],
            {
                str(consumer_path): "container:consumer-receiver",
                str(vendor_path): "container:consumer-receiver",
            },
        )
        record = provider.poll(1000.0)[0]
        self.assertIs(record.device_kind, DeviceKind.KEYBOARD)
        self.assertTrue(record.recognized)
        self.assertIs(record.status_reason, BatteryStatusReason.NoProfile)

    def test_missing_path_is_logged_with_discover_drop_fields(self):
        valid_path = b"\\\\?\\HID#VID_1234&PID_0023&MI_00#keyboard"
        valid = info(VID, 0x0023, 1, 6, valid_path)
        dropped = info(VID, 0x0024, 1, 6, None)
        dropped["container_id"] = "container:missing"
        provider, _ = self.make_provider(
            [valid, dropped],
            {str(valid_path): "container:keyboard-valid"},
        )
        with self.assertLogs("BatteryTrayHub.battery.hid24g", level="WARNING") as capture:
            records = provider.poll(1000.0)
        self.assertEqual(len(records), 1)
        self.assertIs(records[0].device_kind, DeviceKind.KEYBOARD)
        self.assertTrue(
            any(
                "[Discover-Drop] Reason=missing-device-path "
                "ContainerId=container:missing VidPid=1234:0024 "
                "UsagePage=0x0001 Usage=0x0006 Role=keyboard"
                in line
                for line in capture.output
            )
        )

    def test_unresolved_pnp_mapping_falls_back_instead_of_dropping(self):
        first_path = b"\\\\?\\HID#VID_1234&PID_0025&MI_00#keyboard-left"
        second_path = b"\\\\?\\HID#VID_1234&PID_0025&MI_01&Col01#keyboard-right"
        first = info(VID, 0x0025, 1, 6, first_path)
        second = info(VID, 0x0025, 1, 6, second_path)
        first["product_string"] = "2.4G Wireless Receiver"
        second["product_string"] = "2.4G Wireless Receiver"
        # Resolver only maps the first interface; the second still carries the
        # same ContainerId and must merge into the same physical record.
        second["container_id"] = "keyboard-partial"
        provider, _ = self.make_provider(
            [first, second],
            {str(first_path): "container:keyboard-partial"},
        )
        records = provider.poll(1000.0)
        self.assertEqual(len(records), 1)
        self.assertTrue(records[0].recognized)
        self.assertIs(records[0].device_kind, DeviceKind.KEYBOARD)
        self.assertIn(
            second_path.decode("ascii"),
            provider._states[next(iter(provider._states))].group.ChildDevicePaths,
        )


class ProfileReadTests(HidTestCase):
    def setUp(self):
        super().setUp()
        self.write_profile()
        self.entries = receiver_entries(CMD_1, IN_1) + receiver_entries(CMD_2, IN_2)
        self.groups = {
            str(CMD_1): "USB\\VID_1234&PID_0001\\PORT1",
            str(IN_1): "USB\\VID_1234&PID_0001\\PORT1",
            str(CMD_2): "USB\\VID_1234&PID_0001\\PORT2",
            str(IN_2): "USB\\VID_1234&PID_0001\\PORT2",
        }
        self.provider, self.backend = self.make_provider(
            self.entries,
            self.groups,
            feature_replies={
                CMD_1: (IN_1, [FRAME_74]),
                CMD_2: (IN_2, [FRAME_55]),
            },
        )

    def test_two_identical_receivers_are_distinct_and_first_read_is_delayed(self):
        waiting = self.provider.poll(1000.0)
        self.assertEqual(len(waiting), 2)
        self.assertTrue(all(item.is_connected for item in waiting))
        self.assertTrue(all(item.battery_percent is None for item in waiting))
        self.assertTrue(
            all(item.status_reason is BatteryStatusReason.Unsupported for item in waiting)
        )
        self.assertEqual(self.backend.feature_sent, [])
        self.assertEqual(self.provider.next_due(1000.0), 1002.0)

        self.provider.poll(1001.999)
        self.assertEqual(self.backend.feature_sent, [])

        records = self.provider.poll(1002.0)
        self.assertEqual(len(records), 2)
        self.assertEqual(
            {item.device_key for item in records},
            {"hid24g:1234:0001:other"},
        )
        self.assertEqual(
            {item.session_key for item in records},
            {
                "hid24g:1234:0001:USB\\VID_1234&PID_0001\\PORT1",
                "hid24g:1234:0001:USB\\VID_1234&PID_0001\\PORT2",
            },
        )
        self.assertEqual(sorted(item.battery_percent for item in records), [55, 74])
        self.assertTrue(
            all(item.status_reason is BatteryStatusReason.Ok for item in records)
        )
        self.assertTrue(
            all(item.confidence is BatteryConfidence.High for item in records)
        )
        self.assertEqual(len(self.backend.feature_sent), 2)
        self.assertTrue(
            all(raw == bytes.fromhex("AA BB CC") for _, raw in self.backend.feature_sent)
        )
        self.assertEqual(self.backend.closed, 4)
        self.assertEqual(self.provider.next_due(1002.0), 1047.0)

    def test_removing_one_receiver_clears_it_and_keeps_the_other(self):
        self.provider.poll(1000.0)
        self.provider.poll(1002.0)
        self.backend.entries = receiver_entries(CMD_2, IN_2)
        records = self.provider.poll(1047.0)
        by_port = {item.session_key.rsplit("\\", 1)[-1]: item for item in records}
        removed = by_port["PORT1"]
        kept = by_port["PORT2"]
        self.assertFalse(removed.is_connected)
        self.assertIsNone(removed.battery_percent)
        self.assertIs(removed.status_reason, BatteryStatusReason.Disconnected)
        self.assertIsNotNone(removed.last_updated_utc)
        self.assertIn("移除", removed.note)
        self.assertTrue(kept.is_connected)
        self.assertEqual(kept.battery_percent, 55)
        self.assertEqual(self.backend.closed, 6)

    def test_replugging_same_receiver_waits_for_firmware_again(self):
        self.provider.poll(1000.0)
        self.provider.poll(1002.0)
        self.backend.entries = receiver_entries(CMD_2, IN_2)
        self.provider.poll(1047.0)
        self.backend.entries = receiver_entries(CMD_1, IN_1) + receiver_entries(CMD_2, IN_2)
        waiting = self.provider.poll(1047.5)
        replugged = next(item for item in waiting if item.session_key.endswith("PORT1"))
        self.assertTrue(replugged.is_connected)
        self.assertIsNone(replugged.battery_percent)
        self.assertIs(replugged.status_reason, BatteryStatusReason.Unsupported)
        self.assertIn("等待首次读取", replugged.note)
        self.assertEqual(self.provider.next_due(1047.5), 1049.5)

    def test_access_denied_is_unsupported_not_a_disconnect(self):
        self.provider.poll(1000.0)
        self.backend.denied.add(CMD_2)
        records = self.provider.poll(1002.0)
        denied = next(item for item in records if item.session_key.endswith("PORT2"))
        self.assertTrue(denied.is_connected)
        self.assertIsNone(denied.battery_percent)
        self.assertIs(denied.status_reason, BatteryStatusReason.Unsupported)
        self.assertIn(ACCESS_DENIED_NOTE, denied.note)

    def test_out_of_range_report_is_unsupported_not_a_wrong_percentage(self):
        self.provider.poll(1000.0)
        self.backend.feature_replies[CMD_1] = (IN_1, [FRAME_OUT_OF_RANGE])
        records = self.provider.poll(1002.0)
        first = next(item for item in records if item.session_key.endswith("PORT1"))
        self.assertTrue(first.is_connected)
        self.assertIsNone(first.battery_percent)
        self.assertIs(first.status_reason, BatteryStatusReason.Unsupported)
        self.assertIn("合法区间", first.note)

    def test_manual_refresh_reloads_profiles_without_restarting(self):
        self.profiles_dir.joinpath("profile.json").unlink()
        provider, backend = self.make_provider(
            receiver_entries(CMD_1, IN_1),
            {
                str(CMD_1): "USB\\VID_1234&PID_0001\\PORT1",
                str(IN_1): "USB\\VID_1234&PID_0001\\PORT1",
            },
            feature_replies={CMD_1: (IN_1, [FRAME_74])},
        )
        first = provider.poll(1000.0)[0]
        self.assertIs(first.status_reason, BatteryStatusReason.NoProfile)
        self.write_profile()
        refreshed = provider.poll(1000.0, force=True)[0]
        self.assertTrue(refreshed.is_connected)
        self.assertEqual(refreshed.battery_percent, 74)
        self.assertIs(refreshed.status_reason, BatteryStatusReason.Ok)

    def test_poll_interval_setter_reschedules_hid_reads(self):
        self.provider.poll(1000.0)
        self.provider.poll(1002.0)
        self.assertEqual(len(self.backend.feature_sent), 2)
        self.provider.set_fallback_interval(1800, now=1010.0)
        self.assertEqual(self.provider.next_due(1010.0), 2810.0)
        self.provider.poll(2809.0)
        self.assertEqual(len(self.backend.feature_sent), 2)
        self.provider.poll(2810.0)
        self.assertEqual(len(self.backend.feature_sent), 4)

    def test_invalid_profile_file_isolated_and_device_falls_back(self):
        self.profiles_dir.joinpath("profile.json").unlink()
        (self.profiles_dir / "broken.json").write_text("{bad", encoding="utf-8")
        provider, _ = self.make_provider(
            receiver_entries(CMD_1, IN_1),
            {
                str(CMD_1): "USB\\VID_1234&PID_0001\\PORT1",
                str(IN_1): "USB\\VID_1234&PID_0001\\PORT1",
            },
        )
        record = provider.poll(1000.0)[0]
        self.assertIs(record.status_reason, BatteryStatusReason.NoProfile)
        self.assertIn("broken.json", provider.profile_store.errors)

    def test_feature_report_rule_reads_offset_mask_and_range(self):
        feature_profile_dir = Path(self.temp.name) / "feature"
        feature_profile_dir.mkdir()
        (feature_profile_dir / "feature.json").write_text(
            json.dumps(FEATURE_PROFILE), encoding="utf-8"
        )
        entries = [info(VID, PID_FEATURE, 0xFF03, 1, FEATURE_PATH)]
        backend = FakeBackend(entries)
        backend.feature_reports[(FEATURE_PATH, 1)] = bytes(
            [0x12, 0x34, 0x50, 0x00] + [0] * 12
        )
        provider = Hid24GBatteryProvider(
            backend=backend,
            group_resolver=FakeResolver(
                {str(FEATURE_PATH): "USB\\VID_1234&PID_0002\\FEATURE1"}
            ),
            profiles_dir=feature_profile_dir,
            first_read_delay=2.0,
            timeout=0.05,
        )
        provider.poll(1000.0)
        record = provider.poll(1002.0)[0]
        self.assertEqual(record.battery_percent, 80)
        self.assertIs(record.status_reason, BatteryStatusReason.Ok)
        self.assertIs(record.device_kind.value, "other")
        self.assertEqual(backend.closed, 1)

    def test_profile_store_is_loaded_at_startup(self):
        store = ProfileStore(self.profiles_dir)
        store.load()
        self.assertEqual([profile.id for profile in store.profiles], ["test-receiver"])

    def test_valid_serial_dominates_logical_key(self):
        entries = receiver_entries(CMD_1, IN_1) + receiver_entries(CMD_2, IN_2)
        for entry, serial in zip(entries[:2], ("SERIAL-A", "SERIAL-A")):
            entry["serial_number"] = serial
        for entry, serial in zip(entries[2:], ("SERIAL-B", "SERIAL-B")):
            entry["serial_number"] = serial
        groups = {
            str(CMD_1): "USB\\VID_1234&PID_0001\\PORT1",
            str(IN_1): "USB\\VID_1234&PID_0001\\PORT1",
            str(CMD_2): "USB\\VID_1234&PID_0001\\PORT2",
            str(IN_2): "USB\\VID_1234&PID_0001\\PORT2",
        }
        provider, _ = self.make_provider(entries, groups)
        records = provider.poll(1000.0)
        self.assertEqual(
            {item.device_key for item in records},
            {
                "hid24g:sn:1234:0001:SERIAL-A",
                "hid24g:sn:1234:0001:SERIAL-B",
            },
        )

    def test_placeholder_or_missing_serial_falls_back_to_vid_pid_role(self):
        entries = receiver_entries(CMD_1, IN_1)
        for entry in entries:
            entry["serial_number"] = "000000000000"
        provider, _ = self.make_provider(
            entries,
            {
                str(CMD_1): "USB\\VID_1234&PID_0001\\PORT1",
                str(IN_1): "USB\\VID_1234&PID_0001\\PORT1",
            },
        )
        record = provider.poll(1000.0)[0]
        self.assertEqual(record.device_key, "hid24g:1234:0001:other")


class ChildInterfaceAndMigrationTests(HidTestCase):
    def setUp(self):
        super().setUp()
        self.write_profile()

    def test_profile_matches_and_reads_any_child_interface(self):
        other_path = b"\\\\?\\HID#VID_9999&PID_0001&MI_00#other-child"
        entries = [
            # Deliberately put an unrelated child first.  The old group-level
            # lookup used only this entry's VID/PID and missed the profile.
            info(0x9999, 0x0001, 1, 2, other_path),
            info(VID, PID_RECEIVER, 0xFF02, 1, CMD_1),
            info(VID, PID_RECEIVER, 0xFF01, 1, IN_1),
        ]
        group_id = "USB\\VID_1234&PID_0001\\PORT1"
        provider, backend = self.make_provider(
            entries,
            {
                str(other_path): group_id,
                str(CMD_1): group_id,
                str(IN_1): group_id,
            },
            feature_replies={CMD_1: (IN_1, [FRAME_74])},
        )

        waiting = provider.poll(1000.0)[0]
        self.assertIs(waiting.status_reason, BatteryStatusReason.Unsupported)
        self.assertIn("等待首次读取", waiting.note)
        state = next(iter(provider._states.values()))
        self.assertEqual(
            set(state.group.ChildDevicePaths),
            {
                other_path.decode("ascii"),
                CMD_1.decode("ascii"),
                IN_1.decode("ascii"),
            },
        )
        self.assertEqual(state.group.UsagePage, (1, 0xFF01, 0xFF02))
        self.assertEqual(state.group.vendor_id, VID)
        self.assertEqual(state.group.product_id, PID_RECEIVER)
        self.assertEqual(state.profile.id, "test-receiver")

        record = provider.poll(1002.0)[0]
        self.assertEqual(record.battery_percent, 74)
        self.assertIs(record.status_reason, BatteryStatusReason.Ok)
        self.assertEqual(record.device_key, "hid24g:1234:0001:mouse")
        self.assertEqual(
            backend.feature_sent,
            [(CMD_1, bytes.fromhex("AA BB CC"))],
        )

    def test_logical_key_change_retries_read_immediately(self):
        entries = receiver_entries(CMD_1, IN_1)
        for entry in entries:
            entry["serial_number"] = "SERIAL-A"
        group_id = "USB\\VID_1234&PID_0001\\PORT1"
        provider, backend = self.make_provider(
            entries,
            {str(CMD_1): group_id, str(IN_1): group_id},
            feature_replies={CMD_1: (IN_1, [FRAME_74])},
        )
        self.assertEqual(provider.poll(1000.0)[0].device_key, "hid24g:sn:1234:0001:SERIAL-A")
        self.assertEqual(provider.poll(1002.0)[0].battery_percent, 74)
        self.assertEqual(len(backend.feature_sent), 1)

        # The serial becomes a placeholder, so the LogicalKey migrates to the
        # VID/PID/role fallback.  The old percentage/history is still valid,
        # which must trigger TryReadBattery now instead of waiting 45 seconds.
        for entry in entries:
            entry["serial_number"] = "000000000000"
        record = provider.poll(1003.0)[0]
        self.assertEqual(record.device_key, "hid24g:1234:0001:other")
        self.assertEqual(record.battery_percent, 74)
        self.assertIs(record.status_reason, BatteryStatusReason.Ok)
        self.assertEqual(len(backend.feature_sent), 2)

    def test_new_usb_session_inherits_history_and_retries_immediately(self):
        group_one = "USB\\VID_1234&PID_0001\\PORT1"
        group_two = "USB\\VID_1234&PID_0001\\PORT2"
        provider, backend = self.make_provider(
            receiver_entries(CMD_1, IN_1),
            {str(CMD_1): group_one, str(IN_1): group_one},
            feature_replies={CMD_1: (IN_1, [FRAME_74])},
        )
        self.assertEqual(provider.poll(1000.0)[0].battery_percent, None)
        self.assertEqual(provider.poll(1002.0)[0].battery_percent, 74)
        self.assertEqual(len(backend.feature_sent), 1)

        provider.group_resolver.groups = {
            str(CMD_1): group_two,
            str(IN_1): group_two,
        }
        records = provider.poll(1003.0)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].battery_percent, 74)
        self.assertTrue(records[0].session_key.endswith("PORT2"))
        self.assertEqual(len(backend.feature_sent), 2)

    def test_profile_migration_logs_immediate_match(self):
        entries = receiver_entries(CMD_1, IN_1)
        for entry in entries:
            entry["serial_number"] = "SERIAL-A"
        group_id = "USB\\VID_1234&PID_0001\\PORT1"
        provider, _ = self.make_provider(
            entries,
            {str(CMD_1): group_id, str(IN_1): group_id},
            feature_replies={CMD_1: (IN_1, [FRAME_74])},
        )
        provider.poll(1000.0)
        with self.assertLogs("BatteryTrayHub.battery.hid24g", level="INFO") as capture:
            provider.poll(1002.0)
        self.assertTrue(
            any(
                "[24G-Battery] LogicalKey=hid24g:sn:1234:0001:SERIAL-A "
                "MatchedProfile=test-receiver ChildCount=2 ReadResult=Matched"
                in line
                for line in capture.output
            )
        )


class CompositeReceiverDecouplingTests(HidTestCase):
    def test_composite_receiver_keeps_one_stable_serial_key(self):
        entries, _ = combo_receiver_entries()
        for entry in entries:
            entry["serial_number"] = "SERIAL-A"
        group_id = "USB\\VID_1234&PID_0001\\PORT1"
        provider, _ = self.make_provider(
            entries,
            {str(entry["path"]): group_id for entry in entries},
        )
        records = provider.poll(1000.0)
        self.assertEqual(len(records), 1)
        self.assertEqual(
            {record.device_key for record in records},
            {"hid24g:sn:1234:0001:SERIAL-A"},
        )

    def test_removing_keyboard_profile_keeps_the_single_keyboard_record(self):
        self.write_profile("mouse.json", RECEIVER_PROFILE)
        self.write_profile("keyboard.json", COMBO_KEYBOARD_PROFILE)
        entries, keyboard_vendor_path = combo_receiver_entries()
        group_id = "USB\\VID_1234&PID_0001\\PORT1"
        provider, backend = self.make_provider(
            entries,
            {
                str(entry["path"]): group_id
                for entry in entries
            },
            feature_replies={CMD_1: (IN_1, [FRAME_74])},
        )
        backend.feature_reports[(keyboard_vendor_path, 1)] = bytes(
            [0x12, 0x34, 0x60] + [0] * 13
        )
        self.assertEqual(len(provider.poll(1000.0)), 1)
        records = provider.poll(1002.0)
        self.assertEqual(len(records), 1)
        self.assertIs(records[0].device_kind, DeviceKind.KEYBOARD)
        self.assertEqual(records[0].battery_percent, 96)
        self.assertTrue(records[0].recognized)

        # Remove the keyboard protocol, keep the mouse protocol.  Discovery
        # and role admission must not change: the keyboard row remains, only
        # its battery percentage becomes unknown.  The mouse rule must not
        # attach to this receiver just because its target Usage exists on a
        # child interface.
        (self.profiles_dir / "keyboard.json").unlink()
        records = provider.poll(1002.0, force=True)
        self.assertEqual(len(records), 1)
        keyboard = records[0]
        self.assertIs(keyboard.device_kind, DeviceKind.KEYBOARD)
        self.assertTrue(keyboard.recognized)
        self.assertIs(keyboard.connection_state, BatteryConnectionState.Connected)
        self.assertIsNone(keyboard.battery_percent)
        self.assertIs(keyboard.status_reason, BatteryStatusReason.NoProfile)


class ReadResultLoggingTests(HidTestCase):
    def test_no_profile_is_logged_with_empty_profile(self):
        entries = receiver_entries(CMD_1, IN_1)
        group_id = "USB\\VID_1234&PID_0001\\PORT1"
        provider, _ = self.make_provider(
            entries,
            {str(CMD_1): group_id, str(IN_1): group_id},
        )
        with self.assertLogs("BatteryTrayHub.battery.hid24g", level="INFO") as capture:
            provider.poll(1000.0)
        self.assertTrue(
            any(
                "[24G-Battery] LogicalKey=hid24g:1234:0001:other "
                "MatchedProfile=- ChildCount=2 ReadResult=NoProfile"
                in line
                for line in capture.output
            )
        )

    def test_matched_access_denied_and_parse_error_are_distinct(self):
        self.write_profile()
        group_id = "USB\\VID_1234&PID_0001\\PORT1"
        provider, backend = self.make_provider(
            receiver_entries(CMD_1, IN_1),
            {str(CMD_1): group_id, str(IN_1): group_id},
            feature_replies={CMD_1: (IN_1, [FRAME_74])},
        )
        provider.poll(1000.0)
        with self.assertLogs("BatteryTrayHub.battery.hid24g", level="INFO") as capture:
            provider.poll(1002.0)
        self.assertTrue(
            any(
                "MatchedProfile=test-receiver ChildCount=2 ReadResult=Matched"
                in line
                for line in capture.output
            )
        )

        backend.denied.add(CMD_1)
        with self.assertLogs("BatteryTrayHub.battery.hid24g", level="INFO") as capture:
            denied = provider.poll(1047.0)[0]
        self.assertIs(denied.status_reason, BatteryStatusReason.Unsupported)
        self.assertTrue(
            any(
                "MatchedProfile=test-receiver ChildCount=2 ReadResult=AccessDenied"
                in line
                for line in capture.output
            )
        )

        backend.denied.clear()
        backend.feature_replies[CMD_1] = (IN_1, [FRAME_OUT_OF_RANGE])
        with self.assertLogs("BatteryTrayHub.battery.hid24g", level="INFO") as capture:
            invalid = provider.poll(1092.0)[0]
        self.assertIs(invalid.status_reason, BatteryStatusReason.Unsupported)
        self.assertTrue(
            any(
                "MatchedProfile=test-receiver ChildCount=2 ReadResult=ParseError"
                in line
                for line in capture.output
            )
        )


class TransportDetectionTests(HidTestCase):
    def test_bluetooth_bus_type_wins_over_usb_product_names(self):
        path = b"\\\\?\\HID#VID_045E&PID_02E0&IG_00#bt-pad"
        entry = info(0x045E, 0x02E0, 1, 5, path)
        entry["product_string"] = "Xbox Bluetooth Gamepad"
        entry["bus_type"] = 2
        provider, _ = self.make_provider(
            [entry],
            {str(path): "container:bt-pad"},
        )
        record = provider.poll(1000.0)[0]
        self.assertIs(record.transport, BatteryTransport.BluetoothHid)
        self.assertEqual(record.transport.label, "蓝牙 HID")

    def test_bthnum_path_is_also_bluetooth_hid(self):
        path = (
            b"\\\\?\\HID#{00001124-0000-1000-8000-00805f9b34fb}"
            b"&VID_045E&PID_02E0#bt-keyboard"
        )
        entry = info(0x045E, 0x02E0, 1, 6, path)
        entry["product_string"] = "2.4G Wireless Receiver"
        provider, _ = self.make_provider(
            [entry],
            {str(path): "container:bt-keyboard"},
        )
        record = provider.poll(1000.0)[0]
        self.assertIs(record.transport, BatteryTransport.BluetoothHid)

    def test_profile_transport_2g_overrides_misleading_product_name(self):
        profile = dict(RECEIVER_PROFILE, transport="2.4g")
        self.write_profile("mouse.json", profile)
        entries = receiver_entries(CMD_1, IN_1)
        for entry in entries:
            entry["product_string"] = "Wired Gaming Mouse"
        group_id = "USB\\VID_1234&PID_0001\\PORT1"
        provider, _ = self.make_provider(
            entries,
            {str(CMD_1): group_id, str(IN_1): group_id},
        )
        record = provider.poll(1000.0)[0]
        self.assertIs(record.transport, BatteryTransport.Dongle24G)
        self.assertEqual(record.transport.label, "2.4G 接收器")

    def test_product_name_2g_receiver_is_detected_without_profile(self):
        path = b"\\\\?\\HID#VID_3554&PID_FA09&MI_01#receiver"
        entry = info(0x3554, 0xFA09, 1, 6, path)
        entry["product_string"] = "2.4G Wireless Receiver"
        provider, _ = self.make_provider(
            [entry],
            {str(path): "container:receiver"},
        )
        record = provider.poll(1000.0)[0]
        self.assertIs(record.transport, BatteryTransport.Dongle24G)

    def test_remaining_usb_hid_defaults_to_usb_wired(self):
        path = b"\\\\?\\HID#VID_09DA&PID_72FB&MI_00#usb-keyboard"
        entry = info(0x09DA, 0x72FB, 1, 6, path)
        entry["product_string"] = "USB DEVICE"
        provider, _ = self.make_provider(
            [entry],
            {str(path): "container:usb-keyboard"},
        )
        record = provider.poll(1000.0)[0]
        self.assertIs(record.transport, BatteryTransport.UsbWired)
        self.assertEqual(record.transport.label, "USB 有线")


class PnpGroupingTests(unittest.TestCase):
    def test_interface_children_share_composite_usb_instance(self):
        parent = (
            "USB\\VID_1234&PID_0001&MI_02\\7&AAA&0&0002",
            "USB\\VID_1234&PID_0001\\6&USB_PORT_1&0&2",
            "USB\\ROOT_HUB30\\5&ROOT&0&0",
        )
        nodes = [
            PnpNode(
                "HID\\VID_1234&PID_0001&MI_02\\8&CMD",
                container_id="container-1",
                parent_chain=parent,
            ),
            PnpNode(
                "HID\\VID_1234&PID_0001&MI_01&COL05\\8&INPUT",
                container_id="container-1",
                parent_chain=parent,
            ),
        ]
        resolver = WindowsHidGroupResolver(enumerator=lambda: nodes)
        result = resolver.resolve(
            [
                {"path": b"\\\\?\\HID#VID_1234&PID_0001&MI_02#8&CMD#{guid}"},
                {"path": b"\\\\?\\HID#VID_1234&PID_0001&MI_01&Col05#8&INPUT#{guid}"},
            ]
        )
        self.assertEqual(len(set(result.values())), 1)
        self.assertEqual(next(iter(result.values())), "container:container-1")

    def test_different_containers_under_same_usb_parent_are_merged(self):
        parent = (
            "USB\\VID_1234&PID_0001&MI_02\\7&BBB&0&0002",
            "USB\\VID_1234&PID_0001\\6&USB_PORT_2&0&2",
            "USB\\ROOT_HUB30\\5&ROOT&0&0",
        )
        nodes = [
            PnpNode(
                "HID\\VID_1234&PID_0001&MI_02\\8&CMD",
                container_id="container-a",
                parent_chain=parent,
            ),
            PnpNode(
                "HID\\VID_1234&PID_0001&MI_01&COL05\\8&INPUT",
                container_id="container-b",
                parent_chain=parent,
            ),
        ]
        resolver = WindowsHidGroupResolver(enumerator=lambda: nodes)
        result = resolver.resolve(
            [
                {"path": b"\\\\?\\HID#VID_1234&PID_0001&MI_02#8&CMD#{guid}"},
                {"path": b"\\\\?\\HID#VID_1234&PID_0001&MI_01&Col05#8&INPUT#{guid}"},
            ]
        )
        self.assertEqual(len(set(result.values())), 1)
        self.assertTrue(next(iter(result.values())).startswith("container:"))

    def test_all_zero_container_id_falls_back_to_parent_usb_instance(self):
        parent = (
            "USB\\VID_1234&PID_0001&MI_02\\7&AAA&0&0002",
            "USB\\VID_1234&PID_0001\\6&USB_PORT_1&0&2",
            "USB\\ROOT_HUB30\\5&ROOT&0&0",
        )
        zero = "00000000-0000-0000-0000-000000000000"
        nodes = [
            PnpNode(
                "HID\\VID_1234&PID_0001&MI_02\\8&CMD",
                container_id=zero,
                parent_chain=parent,
            ),
            PnpNode(
                "HID\\VID_1234&PID_0001&MI_01&COL05\\8&INPUT",
                container_id=zero,
                parent_chain=parent,
            ),
        ]
        resolver = WindowsHidGroupResolver(enumerator=lambda: nodes)
        result = resolver.resolve(
            [
                {"path": b"\\\\?\\HID#VID_1234&PID_0001&MI_02#8&CMD#{guid}"},
                {"path": b"\\\\?\\HID#VID_1234&PID_0001&MI_01&Col05#8&INPUT#{guid}"},
            ]
        )
        self.assertEqual(len(set(result.values())), 1)
        self.assertEqual(
            next(iter(result.values())),
            "usb:USB\\VID_1234&PID_0001\\6&USB_PORT_1&0&2",
        )

    def test_usb_fallback_strips_mi_interface_suffix(self):
        parent = (
            "USB\\VID_1234&PID_0001&MI_02\\7&AAA&0&0002",
            "USB\\ROOT_HUB30\\5&ROOT&0&0",
        )
        node = PnpNode(
            "HID\\VID_1234&PID_0001&MI_02\\8&CMD",
            container_id="",
            parent_chain=parent,
        )
        resolver = WindowsHidGroupResolver(enumerator=lambda: [node])
        result = resolver.resolve(
            [{"path": b"\\\\?\\HID#VID_1234&PID_0001&MI_02#8&CMD#{guid}"}]
        )
        self.assertEqual(
            next(iter(result.values())),
            "usb:USB\\VID_1234&PID_0001\\7&AAA&0&0002",
        )


if __name__ == "__main__":
    unittest.main()
