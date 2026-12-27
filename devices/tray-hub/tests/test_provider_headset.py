"""Tests for the Windows HFP Bluetooth headset provider."""

import unittest
from unittest.mock import patch

from providers import default_providers
from providers import headset as bluetooth
from providers.headset import (
    BluetoothDevice,
    BluetoothHeadsetSnapshot,
    HeadsetProvider,
    WindowsBluetoothReader,
    address_from_instance_id,
    canonical_address,
    is_hfp_ag_instance,
    parse_battery_property,
    strip_hfp_suffix,
)
from tray_hub.hub import DeviceHub
from tray_hub.models import DeviceKind, DeviceStatus


WH_ADDRESS = "1406A75CD72B"
WH_INSTANCE = (
    r"BTHENUM\{0000111E-0000-1000-8000-00805F9B34FB}"
    r"_VID&0002054C_PID&0EAD\B&58B0627&0&1406A75CD72B_C00000000"
)
SRS_INSTANCE = (
    r"BTHENUM\{0000111E-0000-1000-8000-00805F9B34FB}"
    r"_VID&000103E0_PID&2835\B&58B0627&0&A8E6E8831FBA_C00000000"
)


class FormatTests(unittest.TestCase):
    def test_radio_address_bytes_are_little_endian(self):
        self.assertEqual(canonical_address(bytes.fromhex("2bd75ca70614")), WH_ADDRESS)

    def test_instance_id_address_and_hfp_service(self):
        self.assertEqual(address_from_instance_id(WH_INSTANCE), WH_ADDRESS)
        self.assertTrue(is_hfp_ag_instance(WH_INSTANCE))
        self.assertEqual(address_from_instance_id(SRS_INSTANCE), "A8E6E8831FBA")
        self.assertFalse(
            is_hfp_ag_instance(
                WH_INSTANCE.replace("0000111E", "0000110B")
            )
        )
        self.assertIsNone(address_from_instance_id("BTHENUM\\DEV_1406A75CD72B"))

    def test_battery_property_accepts_byte_or_dword(self):
        self.assertEqual(parse_battery_property(b"F"), 70)
        self.assertEqual(parse_battery_property(b"F\x00\x00\x00"), 70)
        self.assertEqual(parse_battery_property(b"\x00"), 0)
        self.assertEqual(parse_battery_property(b"\x64"), 100)
        self.assertIsNone(parse_battery_property(None))
        self.assertIsNone(parse_battery_property(b""))
        self.assertIsNone(parse_battery_property(b"\x65"))
        self.assertIsNone(parse_battery_property(b"\x01\x02"))

    def test_strip_hfp_suffix(self):
        self.assertEqual(strip_hfp_suffix("WH-CH520 Hands-Free AG"), "WH-CH520")
        self.assertEqual(strip_hfp_suffix("SRS-XB100 hands-free ag"), "SRS-XB100")
        self.assertEqual(strip_hfp_suffix("  普通耳机  "), "普通耳机")


class ReaderMergeTests(unittest.TestCase):
    def test_snapshot_uses_bluetooth_name_and_live_connection(self):
        reader = WindowsBluetoothReader()
        with (
            patch.object(
                reader,
                "bluetooth_devices",
                return_value=[
                    BluetoothDevice(WH_ADDRESS, "WH-CH520", True),
                    BluetoothDevice("A8E6E8831FBA", "SRS-XB100", False),
                ],
            ),
            patch.object(
                reader,
                "battery_nodes",
                return_value=[
                    bluetooth._BatteryNode(WH_ADDRESS, "WH-CH520 Hands-Free AG", 70),
                    bluetooth._BatteryNode("A8E6E8831FBA", "SRS-XB100 Hands-Free AG", 40),
                ],
            ),
        ):
            snapshots = reader.snapshot()
        self.assertEqual(
            snapshots,
            [
                BluetoothHeadsetSnapshot(WH_ADDRESS, "WH-CH520", 70, True),
                BluetoothHeadsetSnapshot("A8E6E8831FBA", "SRS-XB100", 40, False),
            ],
        )

    def test_snapshot_falls_back_to_node_name_when_radio_has_no_entry(self):
        reader = WindowsBluetoothReader()
        with (
            patch.object(reader, "bluetooth_devices", return_value=[]),
            patch.object(
                reader,
                "battery_nodes",
                return_value=[
                    bluetooth._BatteryNode(WH_ADDRESS, "WH-CH520 Hands-Free AG", 70)
                ],
            ),
        ):
            snapshots = reader.snapshot()
        self.assertEqual(snapshots[0].name, "WH-CH520")
        self.assertFalse(snapshots[0].connected)

    def test_signature_only_changes_for_connected_addresses(self):
        reader = WindowsBluetoothReader()
        with patch.object(
            reader,
            "bluetooth_devices",
            return_value=[
                BluetoothDevice(WH_ADDRESS, "WH-CH520", True),
                BluetoothDevice("A8E6E8831FBA", "SRS-XB100", False),
            ],
        ):
            self.assertEqual(reader.signature(), (WH_ADDRESS,))
        with patch.object(
            reader,
            "bluetooth_devices",
            return_value=[
                BluetoothDevice(WH_ADDRESS, "WH-CH520", False),
                BluetoothDevice("A8E6E8831FBA", "SRS-XB100", False),
            ],
        ):
            self.assertEqual(reader.signature(), ())


class FakeReader:
    def __init__(self, snapshots=()):
        self.snapshots = list(snapshots)
        self.fail = False
        self.signature_value = ("fake",)

    def snapshot(self):
        if self.fail:
            raise OSError("radio unavailable")
        return list(self.snapshots)

    def signature(self):
        return self.signature_value


class ProviderTests(unittest.TestCase):
    def test_connected_headset_is_online_and_charging_is_unknown(self):
        reader = FakeReader(
            [
                BluetoothHeadsetSnapshot(WH_ADDRESS, "WH-CH520", 70, True),
                BluetoothHeadsetSnapshot("A8E6E8831FBA", "SRS-XB100", 40, False),
            ]
        )
        provider = HeadsetProvider(reader)
        observations = provider.poll(1000.0)
        self.assertEqual(len(observations), 1)
        obs = observations[0]
        self.assertEqual(obs.id, f"headset:{WH_ADDRESS}")
        self.assertEqual(obs.name, "WH-CH520")
        self.assertEqual(obs.kind, DeviceKind.HEADSET)
        self.assertEqual(obs.percent, 70)
        self.assertIsNone(obs.charging)
        self.assertEqual(obs.transport, "蓝牙")
        self.assertTrue(obs.present)
        self.assertEqual(obs.note, "")
        self.assertEqual(provider.id, "headset")

    def test_disconnected_device_is_kept_offline_after_it_was_seen(self):
        reader = FakeReader(
            [BluetoothHeadsetSnapshot(WH_ADDRESS, "WH-CH520", 70, True)]
        )
        provider = HeadsetProvider(reader)
        self.assertEqual(provider.poll(1000.0)[0].percent, 70)

        reader.snapshots = [
            BluetoothHeadsetSnapshot(WH_ADDRESS, "WH-CH520", 70, False)
        ]
        obs = provider.poll(1060.0)[0]
        self.assertEqual(obs.id, f"headset:{WH_ADDRESS}")
        self.assertEqual(obs.name, "WH-CH520")
        self.assertIsNone(obs.percent)
        self.assertFalse(obs.present)
        self.assertEqual(obs.note, "蓝牙未连接")

        reader.snapshots = [
            BluetoothHeadsetSnapshot(WH_ADDRESS, "WH-CH520", 69, True)
        ]
        obs = provider.poll(1120.0)[0]
        self.assertEqual(obs.percent, 69)
        self.assertTrue(obs.present)
        self.assertEqual(obs.note, "")

    def test_disconnect_marks_a_known_device_offline_even_if_node_vanishes(self):
        reader = FakeReader(
            [BluetoothHeadsetSnapshot(WH_ADDRESS, "WH-CH520", 70, True)]
        )
        provider = HeadsetProvider(reader)
        provider.poll(1000.0)
        reader.snapshots = []
        obs = provider.poll(1060.0)[0]
        self.assertFalse(obs.present)
        self.assertEqual(obs.note, "蓝牙未连接")
        self.assertEqual(obs.name, "WH-CH520")

    def test_failed_scan_temporarily_keeps_last_reading_as_sleeping(self):
        reader = FakeReader(
            [BluetoothHeadsetSnapshot(WH_ADDRESS, "WH-CH520", 70, True)]
        )
        provider = HeadsetProvider(reader)
        provider.poll(1000.0)
        reader.fail = True
        obs = provider.poll(1060.0)[0]
        self.assertTrue(obs.present)
        self.assertIsNone(obs.percent)
        self.assertIn("蓝牙状态读取失败", obs.note)
        reader.fail = False
        reader.snapshots = [
            BluetoothHeadsetSnapshot(WH_ADDRESS, "WH-CH520", 68, True)
        ]
        self.assertEqual(provider.poll(1120.0)[0].percent, 68)

    def test_connected_device_without_a_reading_is_present_but_empty(self):
        reader = FakeReader(
            [BluetoothHeadsetSnapshot(WH_ADDRESS, "WH-CH520", None, True)]
        )
        obs = HeadsetProvider(reader).poll(1000.0)[0]
        self.assertTrue(obs.present)
        self.assertIsNone(obs.percent)
        self.assertEqual(obs.note, bluetooth.NO_READING_NOTE)

    def test_topology_signature_is_delegated(self):
        reader = FakeReader()
        reader.signature_value = (WH_ADDRESS,)
        provider = HeadsetProvider(reader)
        self.assertEqual(provider.topology_signature(), (WH_ADDRESS,))

    def test_default_providers_registers_headset_after_mouse_and_keyboard(self):
        providers = default_providers()
        self.assertEqual([provider.id for provider in providers], ["mouse", "keyboard", "headset"])
        self.assertIsInstance(providers[2], HeadsetProvider)


class HubIntegrationTests(unittest.TestCase):
    def test_hub_can_focus_and_offline_the_bluetooth_headset(self):
        reader = FakeReader(
            [BluetoothHeadsetSnapshot(WH_ADDRESS, "WH-CH520", 70, True)]
        )
        hub = DeviceHub([HeadsetProvider(reader)])
        hub.poll_all(1000.0)
        device = hub.get_device(f"headset:{WH_ADDRESS}")
        self.assertEqual(device.status, DeviceStatus.ONLINE)
        self.assertEqual(device.percent, 70)
        self.assertEqual(device.kind, DeviceKind.HEADSET)
        self.assertEqual(hub.current_device().id, device.id)

        reader.snapshots = [
            BluetoothHeadsetSnapshot(WH_ADDRESS, "WH-CH520", 70, False)
        ]
        hub.poll_all(1060.0)
        device = hub.get_device(f"headset:{WH_ADDRESS}")
        self.assertEqual(device.status, DeviceStatus.OFFLINE)
        self.assertEqual(device.percent, 70)
        self.assertIsNone(hub.current_device())


if __name__ == "__main__":
    unittest.main()
