"""Optional BLE GATT channel with a fake backend (no radio required)."""

import unittest

from tray_hub.battery.ble import (
    BATTERY_SERVICE_UUID,
    BleBatteryProvider,
    BleDevice,
    BleReading,
)

ADDRESS = "AABBCCDDEEFF"
NORMALIZED = ADDRESS


class FakeBleBackend:
    def __init__(self, devices=(), readings=None):
        self.devices = list(devices)
        self.readings = dict(readings or {})
        self.read_calls = []
        self.fail_discover = False

    def discover(self):
        if self.fail_discover:
            raise OSError("adapter unavailable")
        return list(self.devices)

    def read_battery(self, address):
        self.read_calls.append(address)
        value = self.readings.get(address, 61)
        if isinstance(value, BleReading):
            return value
        return BleReading(value, "", f"ble:{address}")


class ProviderTests(unittest.TestCase):
    def test_only_battery_service_devices_are_considered(self):
        backend = FakeBleBackend(
            [
                BleDevice(
                    "AA:BB:CC:DD:EE:FF",
                    "Headset",
                    (BATTERY_SERVICE_UUID,),
                    NORMALIZED,
                ),
                BleDevice("11:22:33:44:55:66", "No Battery", ("00001800-0000-1000-8000-00805F9B34FB",)),
            ],
            {"AABBCCDDEEFF": 61},
        )
        provider = BleBatteryProvider(backend, first_read_delay=2.0)
        waiting = provider.poll(1000.0)
        self.assertEqual(len(waiting), 1)
        self.assertEqual(waiting[0].device_key, "bluetooth:AABBCCDDEEFF")
        self.assertEqual(waiting[0].transport.value, "bluetooth_ble")
        online = provider.poll(1002.0)[0]
        self.assertTrue(online.is_connected)
        self.assertEqual(online.battery_percent, 61)
        self.assertEqual(online.confidence.value, "high")
        self.assertEqual(backend.read_calls, ["AABBCCDDEEFF"])

    def test_disconnect_and_failed_read_clear_live_value(self):
        backend = FakeBleBackend(
            [BleDevice(ADDRESS, "Headset", (BATTERY_SERVICE_UUID,))],
            {NORMALIZED: 61},
        )
        provider = BleBatteryProvider(backend, first_read_delay=2.0)
        provider.poll(1000.0)
        online = provider.poll(1002.0)[0]
        updated = online.last_updated_utc
        backend.readings[NORMALIZED] = BleReading(None, "GATT failed")
        failed = provider.poll(1047.0)[0]
        self.assertFalse(failed.is_connected)
        self.assertIsNone(failed.battery_percent)
        self.assertEqual(failed.note, "GATT failed")
        backend.devices = []
        disconnected = provider.poll(1092.0)[0]
        self.assertFalse(disconnected.is_connected)
        self.assertIsNone(disconnected.battery_percent)
        self.assertEqual(disconnected.last_updated_utc, updated)
        self.assertEqual(len(backend.read_calls), 2)

    def test_scan_failure_keeps_previous_identity_offline(self):
        backend = FakeBleBackend([BleDevice(ADDRESS, "Headset", (BATTERY_SERVICE_UUID,))])
        provider = BleBatteryProvider(backend, first_read_delay=2.0)
        provider.poll(1000.0)
        provider.poll(1002.0)
        backend.fail_discover = True
        offline = provider.poll(1047.0)[0]
        self.assertFalse(offline.is_connected)
        self.assertIsNone(offline.battery_percent)
        self.assertIn("扫描失败", offline.note)


if __name__ == "__main__":
    unittest.main()
