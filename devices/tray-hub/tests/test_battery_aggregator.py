"""Aggregator dedup/conflict rules and Hub scheduling integration."""

import unittest
from dataclasses import replace
from datetime import datetime, timezone

from providers import default_providers
from providers.base import ProviderInfo
from tray_hub.battery.aggregator import BatteryAggregator
from tray_hub.battery.models import (
    BatteryConfidence,
    BatteryConnectionState,
    BatteryStatusReason,
    BatteryTransport,
    UnifiedDeviceBattery,
)
from tray_hub.battery.provider import UnifiedBatteryProvider
from tray_hub.hub import DeviceHub
from tray_hub.menu import device_menu_title, tooltip_text
from tray_hub.models import DeviceKind, DeviceObservation, DeviceStatus
from tray_hub.state import Config

MAC = "1406A75CD72B"
HID_KEY = "hid24g:1234:0001:USB\\VID_1234&PID_0001\\PORT1"


def battery(
    key,
    transport,
    percent,
    *,
    confidence=BatteryConfidence.High,
    connected=None,
    name=None,
    kind=DeviceKind.OTHER,
    source="source",
    updated=None,
    session_key="",
):
    connected = percent is not None if connected is None else connected
    return UnifiedDeviceBattery(
        device_key=key,
        display_name=name or key,
        transport=transport,
        battery_percent=percent,
        confidence=confidence,
        connection_state=(
            BatteryConnectionState.Connected
            if connected
            else BatteryConnectionState.Disconnected
        ),
        status_reason=(
            BatteryStatusReason.Ok
            if connected and percent is not None
            else (
                BatteryStatusReason.Unsupported
                if connected
                else BatteryStatusReason.Disconnected
            )
        ),
        last_updated_utc=updated or datetime(2026, 1, 1, tzinfo=timezone.utc),
        source_node_id=source,
        device_kind=kind,
        session_key=session_key,
    )


class FakeSource:
    def __init__(self, source_id, transport, records=()):
        self.id = source_id
        self.transport = transport
        self.records = list(records)
        self.fail = False
        self.force_calls = []
        self.due = None
        self.closed = False

    def poll(self, now, *, force=False):
        self.force_calls.append(force)
        if self.fail:
            raise RuntimeError("simulated source failure")
        return list(self.records)

    def topology_signature(self):
        return tuple((item.device_key, item.is_connected) for item in self.records)

    def next_due(self, now):
        return self.due

    def close(self):
        self.closed = True


class DedupTests(unittest.TestCase):
    def test_one_headset_and_one_receiver_produce_exactly_two_records(self):
        hfp = FakeSource(
            "hfp",
            BatteryTransport.BluetoothHfp,
            [battery(f"bluetooth:{MAC}", BatteryTransport.BluetoothHfp, 70, confidence=BatteryConfidence.Medium, kind=DeviceKind.HEADSET, name="WH-CH520")],
        )
        hid = FakeSource(
            "hid",
            BatteryTransport.Dongle24G,
            [battery(HID_KEY, BatteryTransport.Dongle24G, 80, kind=DeviceKind.MOUSE, name="Mouse")],
        )
        aggregator = BatteryAggregator([hfp, hid])
        records = aggregator.poll(1000.0)
        self.assertEqual(len(records), 2)
        self.assertEqual(
            {item.device_key for item in records},
            {f"bluetooth:{MAC}", HID_KEY},
        )
        hub = DeviceHub([UnifiedBatteryProvider(aggregator=aggregator)])
        hub.poll_all(1000.0)
        self.assertEqual(len(hub.snapshot()), 2)
        self.assertEqual(len(set(device.id for device in hub.snapshot())), 2)
        self.assertEqual(hub.active_count(), 2)
        self.assertEqual(hub.get_device(f"headset:{MAC}").percent, 70)
        self.assertEqual(
            hub.get_device(f"battery:{HID_KEY}").percent,
            80,
        )

    def test_ble_active_notification_beats_hfp_cache_for_same_mac(self):
        key = f"bluetooth:{MAC}"
        older = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
        newer = datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc)
        hfp = FakeSource(
            "hfp",
            BatteryTransport.BluetoothHfp,
            [battery(key, BatteryTransport.BluetoothHfp, 70, confidence=BatteryConfidence.Medium, kind=DeviceKind.HEADSET, name="WH-CH520", source="hfp-node", updated=newer)],
        )
        ble = FakeSource(
            "ble",
            BatteryTransport.BluetoothBle,
            [battery(key, BatteryTransport.BluetoothBle, 71, confidence=BatteryConfidence.High, kind=DeviceKind.OTHER, name="BLE Headset", source="gatt-2a19", updated=older)],
        )
        aggregator = BatteryAggregator([hfp, ble])
        record = aggregator.poll(1000.0)[0]
        self.assertEqual(record.transport, BatteryTransport.BluetoothBle)
        self.assertEqual(record.battery_percent, 71)
        self.assertEqual(record.source_node_id, "gatt-2a19")
        self.assertEqual(record.device_kind, DeviceKind.HEADSET)
        self.assertEqual(record.hub_id, f"headset:{MAC}")
        self.assertEqual(len(aggregator.poll(1001.0)), 1)

    def test_hfp_is_used_when_ble_is_unavailable(self):
        key = f"bluetooth:{MAC}"
        hfp = FakeSource(
            "hfp",
            BatteryTransport.BluetoothHfp,
            [battery(key, BatteryTransport.BluetoothHfp, 70, confidence=BatteryConfidence.Medium, source="hfp-node")],
        )
        ble = FakeSource(
            "ble",
            BatteryTransport.BluetoothBle,
            [battery(key, BatteryTransport.BluetoothBle, None, confidence=BatteryConfidence.Low, connected=False, source="ble")],
        )
        record = BatteryAggregator([hfp, ble]).poll(1000.0)[0]
        self.assertEqual(record.transport, BatteryTransport.BluetoothHfp)
        self.assertEqual(record.battery_percent, 70)
        self.assertEqual(record.source_node_id, "hfp-node")

    def test_two_identical_receivers_are_not_merged(self):
        source = FakeSource(
            "hid",
            BatteryTransport.Dongle24G,
            [
                battery(
                    HID_KEY,
                    BatteryTransport.Dongle24G,
                    80,
                    kind=DeviceKind.MOUSE,
                    session_key="USB\\PORT1",
                ),
                battery(
                    HID_KEY,
                    BatteryTransport.Dongle24G,
                    55,
                    kind=DeviceKind.MOUSE,
                    session_key="USB\\PORT2",
                ),
            ],
        )
        records = BatteryAggregator([source]).poll(1000.0)
        self.assertEqual(len(records), 2)
        self.assertEqual({item.logical_key for item in records}, {HID_KEY})
        self.assertEqual(
            {item.session_key for item in records}, {"USB\\PORT1", "USB\\PORT2"}
        )

    def test_source_exception_marks_its_previous_records_offline(self):
        source = FakeSource(
            "hid",
            BatteryTransport.Dongle24G,
            [battery(HID_KEY, BatteryTransport.Dongle24G, 80, kind=DeviceKind.MOUSE)],
        )
        aggregator = BatteryAggregator([source])
        self.assertTrue(aggregator.poll(1000.0)[0].is_connected)
        source.fail = True
        offline = aggregator.poll(1045.0)[0]
        self.assertFalse(offline.is_connected)
        self.assertIsNone(offline.battery_percent)
        self.assertIn("采集器异常", offline.note)

    def test_online_only_state_clears_old_value_and_then_goes_offline(self):
        source = FakeSource(
            "hid",
            BatteryTransport.Dongle24G,
            [battery(HID_KEY, BatteryTransport.Dongle24G, 80, kind=DeviceKind.MOUSE)],
        )
        aggregator = BatteryAggregator([source])
        hub = DeviceHub([UnifiedBatteryProvider(aggregator=aggregator)])
        hub.poll_all(1000.0)
        self.assertEqual(hub.get_device(f"battery:{HID_KEY}").percent, 80)
        source.records = [
            battery(
                HID_KEY,
                BatteryTransport.Dongle24G,
                None,
                confidence=BatteryConfidence.Low,
                connected=True,
                kind=DeviceKind.MOUSE,
                source="hid",
            )
        ]
        source.records[0] = replace(
            source.records[0], note="ERROR_ACCESS_DENIED"
        )
        hub.poll_all(1045.0)
        unknown = hub.get_device(f"battery:{HID_KEY}")
        self.assertEqual(unknown.status, DeviceStatus.ONLINE)
        self.assertIsNone(unknown.percent)
        self.assertIn("ERROR_ACCESS_DENIED", unknown.note)
        self.assertFalse(unknown.id in hub.scheduler.active_ids)
        source.records = []
        hub.poll_all(1090.0)
        offline = hub.get_device(f"battery:{HID_KEY}")
        self.assertEqual(offline.status, DeviceStatus.OFFLINE)
        self.assertIsNone(offline.percent)

    def test_no_profile_renders_connected_without_battery_protocol(self):
        record = replace(
            battery(
                HID_KEY,
                BatteryTransport.Dongle24G,
                None,
                connected=True,
                kind=DeviceKind.MOUSE,
                name="No Profile Mouse",
            ),
            status_reason=BatteryStatusReason.NoProfile,
            note="已连接（无电量协议）",
        )
        source = FakeSource("hid", BatteryTransport.Dongle24G, [record])
        hub = DeviceHub([UnifiedBatteryProvider(aggregator=BatteryAggregator([source]))])
        hub.poll_all(1000.0)
        device = hub.get_device(f"battery:{HID_KEY}")
        self.assertEqual(device.status, DeviceStatus.ONLINE)
        self.assertIsNone(device.percent)
        self.assertEqual(device.status_reason, "NoProfile")
        self.assertIn("已连接（无电量协议）", device_menu_title(device))
        self.assertIn("已连接（无电量协议）", tooltip_text(hub))

    def test_forced_refresh_reaches_every_source_once(self):
        first = FakeSource("a", BatteryTransport.BluetoothHfp)
        second = FakeSource("b", BatteryTransport.Dongle24G)
        aggregator = BatteryAggregator([first, second])
        aggregator.request_refresh()
        aggregator.poll(1000.0)
        self.assertEqual(first.force_calls, [True])
        self.assertEqual(second.force_calls, [True])
        aggregator.poll(1001.0)
        self.assertEqual(first.force_calls, [True, False])
        self.assertEqual(second.force_calls, [True, False])

    def test_available_sources_keep_ble_opt_in(self):
        sources = default_providers()
        self.assertEqual([provider.id for provider in sources], ["unified"])
        self.assertEqual([source.id for source in sources[0].aggregator.sources], ["bluetooth-hfp", "hid-24g"])

    def test_poll_seconds_reaches_builtin_sources_and_updates(self):
        provider = default_providers(poll_seconds=1800)[0]
        battery_sources = provider.aggregator.sources
        for source in battery_sources:
            self.assertEqual(source.fallback_interval, 1800)
        provider.set_poll_interval(3600, now=1000.0)
        for source in battery_sources:
            self.assertEqual(source.fallback_interval, 3600)


class LogicalKeyTests(unittest.TestCase):
    LOGICAL = "hid24g:1234:0001:other"

    def record(self, percent, session, *, connected=None):
        return battery(
            self.LOGICAL,
            BatteryTransport.Dongle24G,
            percent,
            connected=connected,
            kind=DeviceKind.MOUSE,
            source=session,
            session_key=session,
        )

    def test_moving_receiver_to_new_port_takes_over_one_offline_row(self):
        source = FakeSource(
            "hid",
            BatteryTransport.Dongle24G,
            [self.record(None, "USB\\PORT1", connected=False)],
        )
        hub = DeviceHub([UnifiedBatteryProvider(aggregator=BatteryAggregator([source]))])
        hub.poll_all(1000.0)
        offline = hub.snapshot()
        self.assertEqual(len(offline), 1)
        row_id = offline[0].id
        self.assertEqual(row_id, f"battery:{self.LOGICAL}")
        self.assertEqual(offline[0].status, DeviceStatus.OFFLINE)

        # The channel sees the old port's offline shadow plus the new online
        # session in the same poll; only the online one may survive.
        source.records = [
            self.record(None, "USB\\PORT1", connected=False),
            self.record(80, "USB\\PORT2"),
        ]
        hub.poll_all(1045.0)
        online = hub.snapshot()
        self.assertEqual(len(online), 1)
        self.assertEqual(online[0].id, row_id)
        self.assertEqual(online[0].status, DeviceStatus.ONLINE)
        self.assertEqual(online[0].percent, 80)
        self.assertEqual(online[0].logical_key, self.LOGICAL)
        self.assertEqual(online[0].session_key, "USB\\PORT2")

    def test_only_multiple_simultaneous_online_same_logical_key_coexist(self):
        source = FakeSource(
            "hid",
            BatteryTransport.Dongle24G,
            [self.record(80, "USB\\PORT1"), self.record(75, "USB\\PORT2")],
        )
        hub = DeviceHub([UnifiedBatteryProvider(aggregator=BatteryAggregator([source]))])
        hub.poll_all(1000.0)
        devices = hub.snapshot()
        self.assertEqual(len(devices), 2)
        self.assertTrue(all(d.status is DeviceStatus.ONLINE for d in devices))
        self.assertEqual(len({d.id for d in devices}), 2)
        self.assertTrue(
            all(d.logical_key == self.LOGICAL for d in devices)
        )

        # Port 2 goes offline while port 1 stays online: no offline copy.
        source.records = [
            self.record(None, "USB\\PORT2", connected=False),
            self.record(80, "USB\\PORT1"),
        ]
        hub.poll_all(1045.0)
        devices = hub.snapshot()
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0].status, DeviceStatus.ONLINE)
        self.assertEqual(devices[0].session_key, "USB\\PORT1")

        # Both go away: only one historical offline row remains.
        source.records = []
        hub.poll_all(1090.0)
        devices = hub.snapshot()
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0].status, DeviceStatus.OFFLINE)

    def test_offline_history_has_ttl_and_can_be_removed_manually(self):
        source = FakeSource(
            "hid",
            BatteryTransport.Dongle24G,
            [self.record(None, "USB\\PORT1", connected=False)],
        )
        hub = DeviceHub(
            [UnifiedBatteryProvider(aggregator=BatteryAggregator([source]))],
            offline_history_seconds=10.0,
        )
        hub.poll_all(1000.0)
        device = hub.snapshot()[0]
        self.assertEqual(device.offline_since, 1000.0)
        self.assertEqual(hub.next_due(1000.0), 1010.0)
        self.assertFalse(hub.expire(1009.0))
        self.assertEqual(len(hub.snapshot()), 1)
        self.assertTrue(hub.expire(1010.0))
        self.assertEqual(hub.snapshot(), [])

        hub.poll_all(1100.0)
        device = hub.snapshot()[0]
        self.assertTrue(hub.remove_offline_record(device.id, 1101.0))
        self.assertEqual(hub.snapshot(), [])
        self.assertFalse(hub.remove_offline_record(device.id, 1102.0))


class ScheduledProvider:
    id = "scheduled"
    info = ProviderInfo("scheduled", "scheduled test provider")

    def __init__(self):
        self.refresh_requests = 0
        self.next = None

    def poll(self, now):
        return [
            DeviceObservation(
                id="scheduled:mouse",
                name="Mouse",
                kind=DeviceKind.MOUSE,
                percent=80,
                charging=False,
                transport="2.4G 接收器",
                present=True,
            )
        ]

    def topology_signature(self):
        return (("scheduled",),)

    def next_due(self, now):
        return self.next

    def request_refresh(self):
        self.refresh_requests += 1


class HubSchedulingTests(unittest.TestCase):
    def test_provider_next_due_caps_hub_poll_timer(self):
        provider = ScheduledProvider()
        provider.next = 1002.0
        hub = DeviceHub([provider], Config(poll_seconds=45))
        hub.poll_all(1000.0)
        self.assertEqual(hub.next_poll_at, 1002.0)
        self.assertEqual(hub.next_due(1000.0), 1002.0)

    def test_force_poll_requests_provider_refresh(self):
        provider = ScheduledProvider()
        hub = DeviceHub([provider])
        hub.poll_all(1000.0)
        hub.poll_all(1001.0, force=True)
        self.assertEqual(provider.refresh_requests, 1)

    def test_slowest_source_never_delays_an_earlier_due(self):
        provider = ScheduledProvider()
        provider.next = 1100.0
        hub = DeviceHub([provider], Config(poll_seconds=60))
        hub.poll_all(1000.0)
        self.assertEqual(hub.next_poll_at, 1060.0)


if __name__ == "__main__":
    unittest.main()
