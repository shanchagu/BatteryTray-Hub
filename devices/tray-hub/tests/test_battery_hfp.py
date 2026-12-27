"""Unified HFP channel: PnP grouping, delay, unavailable and disconnect rules."""

import unittest
from unittest.mock import patch

from tray_hub.battery.bluetooth_hfp import (
    HFP_UNAVAILABLE_NOTE,
    BluetoothHfpBatteryProvider,
    BluetoothLink,
    HfpDiscovery,
    HfpReading,
    WindowsBluetoothHfpReader,
    address_from_instance_id,
    normalize_address,
)
from tray_hub.battery.windows_pnp import PnpNode

MAC = "1406A75CD72B"
PHONE = "AABBCCDDEEFF"
NO_HFP = "112233445566"
HFP_NODE = (
    r"BTHENUM\{0000111E-0000-1000-8000-00805F9B34FB}"
    r"_VID&0002054C_PID&0EAD\B&58B0627&0&1406A75CD72B_C00000000"
)
BASE_NODE = r"BTHENUM\DEV_1406A75CD72B\B&58B0627&0&BLUETOOTHDEVICE_1406A75CD72B"
PHONE_NODE = (
    r"BTHENUM\{0000111E-0000-1000-8000-00805F9B34FB}"
    r"_VID&00010000_PID&0000\B&58B0627&0&AABBCCDDEEFF_C00000000"
)
NO_HFP_NODE = r"BTHENUM\DEV_112233445566\B&58B0627&0&BLUETOOTHDEVICE_112233445566"


def discovery(mac=MAC, name="WH-CH520", connected=True, hfp_ids=(HFP_NODE,), **kwargs):
    return HfpDiscovery(
        address=mac,
        name=name,
        connected=connected,
        audio=True,
        primary_node_id=BASE_NODE,
        hfp_ag_node_ids=tuple(hfp_ids),
        adapter_id="B&58B0627",
        **kwargs,
    )


class FakeReader:
    def __init__(self, discoveries=(), readings=None):
        self.discoveries = list(discoveries)
        self.readings = dict(readings or {})
        self.read_calls = []

    def discover(self):
        return list(self.discoveries)

    def read_battery(self, item):
        self.read_calls.append(item.address)
        value = self.readings.get(item.address, 70)
        if isinstance(value, HfpReading):
            return value
        if value is None:
            return HfpReading(None, note=HFP_UNAVAILABLE_NOTE)
        return HfpReading(value, HFP_NODE, "")


class FormatTests(unittest.TestCase):
    def test_address_patterns_and_normalization(self):
        self.assertEqual(address_from_instance_id(HFP_NODE), MAC)
        self.assertEqual(address_from_instance_id(f"BTHENUM\\DEV_{MAC}"), MAC)
        self.assertEqual(address_from_instance_id(r"BTHHFENUM\BTHHFPAUDIO\C&1&0&" + MAC), MAC)
        self.assertEqual(normalize_address("14:06:a7:5c:d7:2b"), MAC)
        self.assertIsNone(normalize_address("not a mac"))


class FakePnpReader(WindowsBluetoothHfpReader):
    """Reader that skips Win32 discovery and uses a synthetic PnP tree."""

    def __init__(self, nodes, links):
        self._nodes = tuple(nodes)
        self._links = list(links)
        self._pnp_enumerator = lambda: self._nodes
        self._pnp_cache = ()

    def bluetooth_links(self):
        return list(self._links)


class DiscoveryTests(unittest.TestCase):
    def test_one_mac_collapses_audio_endpoint_and_hfp_nodes(self):
        nodes = [
            PnpNode(BASE_NODE, class_name="Bluetooth", friendly_name="WH-CH520", container_id="c1"),
            PnpNode(HFP_NODE, class_name="Bluetooth", friendly_name="WH-CH520 Hands-Free AG", container_id="c1"),
            PnpNode("SWD\\MMDEVAPI\\Render\\speakers", class_name="AudioEndpoint", friendly_name="Headphones", container_id="c1"),
            PnpNode(PHONE_NODE, class_name="Bluetooth", friendly_name="My Phone", container_id="c2"),
            PnpNode(NO_HFP_NODE, class_name="Bluetooth", friendly_name="No HFP Headset", container_id="c3"),
        ]
        links = [
            BluetoothLink(MAC, "WH-CH520", True, class_of_device=0x00240418),
            BluetoothLink(PHONE, "My Phone", True, class_of_device=0x00020C),
            BluetoothLink(NO_HFP, "No HFP Headset", True, class_of_device=0x00240418),
        ]
        reader = FakePnpReader(nodes, links)
        result = {item.address: item for item in reader.discover()}
        self.assertEqual(set(result), {MAC, NO_HFP})
        self.assertEqual(result[MAC].primary_node_id, BASE_NODE)
        self.assertIn(HFP_NODE, result[MAC].hfp_ag_node_ids)
        self.assertEqual(result[MAC].name, "WH-CH520")
        self.assertEqual(result[MAC].adapter_id, "B&58B0627")
        self.assertEqual(result[NO_HFP].hfp_ag_node_ids, ())
        self.assertTrue(result[NO_HFP].connected)

    def test_source_node_is_the_hfp_node_that_contains_the_property(self):
        nodes = [
            PnpNode(BASE_NODE, container_id="c1"),
            PnpNode(HFP_NODE, container_id="c1"),
        ]
        reader = FakePnpReader(nodes, [BluetoothLink(MAC, "WH-CH520", True, 0x240418)])
        item = reader.discover()[0]
        with patch("tray_hub.battery.bluetooth_hfp.read_devnode_property", return_value=b"F"):
            reading = reader.read_battery(item)
        self.assertEqual(reading.percent, 70)
        self.assertEqual(reading.source_node_id, HFP_NODE)

    def test_missing_property_is_explicitly_unavailable(self):
        nodes = [PnpNode(BASE_NODE, container_id="c1"), PnpNode(HFP_NODE, container_id="c1")]
        reader = FakePnpReader(nodes, [BluetoothLink(MAC, "WH-CH520", True, 0x240418)])
        item = reader.discover()[0]
        with patch("tray_hub.battery.bluetooth_hfp.read_devnode_property", return_value=None):
            reading = reader.read_battery(item)
        self.assertIsNone(reading.percent)
        self.assertEqual(reading.note, HFP_UNAVAILABLE_NOTE)


class ProviderTests(unittest.TestCase):
    def test_delayed_first_read_then_45_second_fallback(self):
        reader = FakeReader([discovery()], {MAC: 70})
        provider = BluetoothHfpBatteryProvider(
            reader, first_read_delay=2.0, fallback_interval=45.0
        )
        waiting = provider.poll(1000.0)[0]
        self.assertTrue(waiting.is_connected)
        self.assertIsNone(waiting.battery_percent)
        self.assertIn("等待首次读取", waiting.note)
        self.assertEqual(provider.next_due(1000.0), 1002.0)
        self.assertEqual(reader.read_calls, [])

        provider.poll(1001.999)
        self.assertEqual(reader.read_calls, [])
        online = provider.poll(1002.0)[0]
        self.assertTrue(online.is_connected)
        self.assertEqual(online.battery_percent, 70)
        self.assertEqual(online.confidence.value, "medium")
        self.assertEqual(online.source_node_id, HFP_NODE)
        self.assertEqual(online.device_key, f"bluetooth:{MAC}")
        self.assertEqual(online.adapter_id, "B&58B0627")
        self.assertEqual(reader.read_calls, [MAC])
        self.assertEqual(provider.next_due(1002.0), 1047.0)
        self.assertEqual(online.last_updated_utc.timestamp(), 1002.0)

    def test_disconnect_clears_live_value_but_keeps_last_update(self):
        reader = FakeReader([discovery()], {MAC: 70})
        provider = BluetoothHfpBatteryProvider(reader, first_read_delay=2.0)
        provider.poll(1000.0)
        online = provider.poll(1002.0)[0]
        updated = online.last_updated_utc
        reader.discoveries = [discovery(connected=False)]
        offline = provider.poll(1060.0)[0]
        self.assertFalse(offline.is_connected)
        self.assertIsNone(offline.battery_percent)
        self.assertEqual(offline.last_updated_utc, updated)
        self.assertEqual(offline.note, "蓝牙未连接")
        self.assertEqual(len(reader.read_calls), 1)
        self.assertIsNone(provider.next_due(1060.0))

    def test_disappearing_hfp_nodes_mark_a_known_device_offline(self):
        reader = FakeReader([discovery()], {MAC: 70})
        provider = BluetoothHfpBatteryProvider(reader, first_read_delay=2.0)
        provider.poll(1000.0)
        provider.poll(1002.0)
        reader.discoveries = []
        offline = provider.poll(1060.0)[0]
        self.assertFalse(offline.is_connected)
        self.assertIsNone(offline.battery_percent)
        self.assertEqual(offline.note, "蓝牙未连接")

    def test_connected_but_hfp_unavailable_never_reuses_old_value(self):
        reader = FakeReader([discovery()], {MAC: 70})
        provider = BluetoothHfpBatteryProvider(reader, first_read_delay=2.0)
        provider.poll(1000.0)
        self.assertEqual(provider.poll(1002.0)[0].battery_percent, 70)
        reader.readings[MAC] = None
        unavailable = provider.poll(1047.0)[0]
        self.assertTrue(unavailable.is_connected)
        self.assertIsNone(unavailable.battery_percent)
        self.assertEqual(unavailable.note, HFP_UNAVAILABLE_NOTE)
        self.assertEqual(unavailable.confidence.value, "low")
        # Recovery is automatic on the next fallback tick.
        reader.readings[MAC] = 68
        recovered = provider.poll(1092.0)[0]
        self.assertTrue(recovered.is_connected)
        self.assertEqual(recovered.battery_percent, 68)

    def test_hfp_node_disappearance_invalidates_reading_before_recheck(self):
        reader = FakeReader([discovery()], {MAC: None})
        provider = BluetoothHfpBatteryProvider(
            reader, first_read_delay=2.0, fallback_interval=45.0
        )
        provider.poll(1000.0)
        self.assertEqual(len(provider.poll(1002.0)), 1)
        reader.discoveries = [discovery(hfp_ids=())]
        changed = provider.poll(1010.0)[0]
        self.assertTrue(changed.is_connected)
        self.assertIsNone(changed.battery_percent)
        self.assertIn("等待首次读取", changed.note)
        self.assertEqual(provider.next_due(1010.0), 1012.0)
        self.assertEqual(len(reader.read_calls), 1)
        unavailable = provider.poll(1012.0)[0]
        self.assertTrue(unavailable.is_connected)
        self.assertEqual(unavailable.note, HFP_UNAVAILABLE_NOTE)

    def test_new_pairing_that_is_not_connected_is_not_listed(self):
        reader = FakeReader(
            [
                discovery(),
                discovery(mac=NO_HFP, name="Offline Headset", connected=False, hfp_ids=()),
            ],
            {MAC: 70},
        )
        provider = BluetoothHfpBatteryProvider(reader)
        records = provider.poll(1000.0)
        self.assertEqual([item.device_key for item in records], [f"bluetooth:{MAC}"])
        provider.poll(1002.0)
        records = provider.poll(1047.0)
        self.assertEqual(len(records), 1)

    def test_discovery_failure_returns_known_entries_offline(self):
        reader = FakeReader([discovery()], {MAC: 70})
        provider = BluetoothHfpBatteryProvider(reader, first_read_delay=2.0)
        provider.poll(1000.0)
        provider.poll(1002.0)
        reader.discover = lambda: (_ for _ in ()).throw(OSError("radio unavailable"))
        records = provider.poll(1047.0)
        self.assertEqual(len(records), 1)
        self.assertFalse(records[0].is_connected)
        self.assertIsNone(records[0].battery_percent)
        self.assertIn("读取失败", records[0].note)


if __name__ == "__main__":
    unittest.main()
