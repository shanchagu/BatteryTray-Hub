"""Flydigi XInput gamepad detection and Space Station pipe protocol tests."""

import gzip
import struct
import unittest

from tray_hub.battery.flydigi import (
    CMD_GET_CONNECTED_DEVICES,
    FlydigiServiceBusy,
    FlydigiServiceDevice,
    FlydigiServiceReader,
    FlydigiServiceUnavailable,
    build_request_frame,
    parse_ipc_response,
    try_parse_fdg_frame,
)
from tray_hub.battery.hid_24g import (
    FlydigiXInputHandler,
    Hid24GBatteryProvider,
    HidGroup,
)
from tray_hub.models import DeviceKind


def varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            byte |= 0x80
        out.append(byte)
        if not value:
            return bytes(out)


def field_varint(number: int, value: int) -> bytes:
    return varint(number << 3) + varint(value)


def field_bytes(number: int, value: bytes) -> bytes:
    return varint((number << 3) | 2) + varint(len(value)) + value


def device_bytes(
    name="Controller (Flydigi Direwolf 4)",
    code="dw4",
    uid="0123456789ABCDEF",
    category=1,
    connect_type=2,
    connected=True,
    level=4,
    vendor_id=0x045E,
    product_id=0x028E,
):
    data = field_bytes(1, name.encode("utf-8"))
    data += field_varint(2, category)
    data += field_varint(3, connect_type)
    data += field_bytes(4, code.encode("utf-8"))
    data += field_bytes(7, uid.encode("ascii"))
    data += field_varint(8, int(connected))
    if level is not None:
        data += field_varint(9, level)
    data += field_varint(11, vendor_id)
    data += field_varint(12, product_id)
    return data


def ipc_response(*devices: bytes, code=0) -> bytes:
    data = field_varint(1, CMD_GET_CONNECTED_DEVICES)
    data += field_varint(3, code)
    values = b"".join(field_bytes(1, device) for device in devices)
    data += field_bytes(5, values)
    return data


class FakeTransport:
    def __init__(self, payload):
        self.payload = payload
        self.frames = []

    def exchange(self, frame, timeout):
        self.frames.append((frame, timeout))
        return self.payload


class FakeService:
    def __init__(self, devices=(), error=None):
        self.devices = list(devices)
        self.error = error
        self.calls = []

    def connected_devices(self, timeout=2.0):
        self.calls.append(timeout)
        if self.error is not None:
            raise self.error
        return list(self.devices)


FLY_PATH = b"\\\\?\\HID#VID_045E&PID_028E&IG_00#8&2041b4c5&0&0000#{guid}"
FLY_GROUP = "USB\\VID_045E&PID_028E\\FLYDIGI_DIREWOLF_4"


def fly_group():
    return HidGroup(
        FLY_GROUP,
        0x045E,
        0x028E,
        (
            {
                "vendor_id": 0x045E,
                "product_id": 0x028E,
                "usage_page": 1,
                "usage": 5,
                "path": FLY_PATH,
                "product_string": "Controller (Flydigi Direwolf 4)",
                "manufacturer_string": "Microsoft",
            },
        ),
    )


class ProtocolTests(unittest.TestCase):
    def test_request_is_the_read_only_get_connected_devices_command(self):
        frame = build_request_frame()
        self.assertEqual(frame[:13], b"FDG_PROTOCOL\n")
        self.assertEqual(struct.unpack_from("<i", frame, 13)[0], 5)
        self.assertEqual(frame[17:], bytes([0x08, 0x81, 0x20, 0x1A, 0x00]))
        self.assertEqual(CMD_GET_CONNECTED_DEVICES, 4097)

    def test_response_parser_returns_connected_devices_and_level(self):
        payload = ipc_response(
            device_bytes(),
            device_bytes(name="Flydigi APEX5", uid="AAAABBBBCCCCDDDD", level=6, connect_type=1),
        )
        devices = parse_ipc_response(payload)
        self.assertEqual(len(devices), 2)
        self.assertEqual(devices[0].product_name, "Controller (Flydigi Direwolf 4)")
        self.assertEqual(devices[0].battery_level, 4)
        self.assertEqual(devices[0].battery_percent, 80)
        self.assertFalse(devices[0].charging)
        self.assertEqual(devices[1].battery_percent, 100)
        self.assertTrue(devices[1].charging)

    def test_service_reader_uses_transport_frame(self):
        payload = ipc_response(device_bytes())
        transport = FakeTransport(payload)
        devices = FlydigiServiceReader(transport).connected_devices(timeout=1.5)
        self.assertEqual(len(devices), 1)
        self.assertEqual(transport.frames[0][0], build_request_frame())
        self.assertEqual(transport.frames[0][1], 1.5)

    def test_plain_compressed_and_chunked_frames(self):
        payload = b"hello service"
        plain = b"FDG_PROTOCOL\n" + struct.pack("<i", len(payload)) + payload
        self.assertEqual(try_parse_fdg_frame(plain[:5]), None)
        self.assertEqual(try_parse_fdg_frame(plain), (payload, len(plain)))

        gz = gzip.compress(payload)
        compressed = b"FDG_COMPRESSED\n" + struct.pack("<i", len(gz)) + gz
        self.assertEqual(try_parse_fdg_frame(compressed), (payload, len(compressed)))

        chunks = [payload[:4], payload[4:]]
        chunked = b"FDG_CHUNK\n" + struct.pack("<ii", len(payload), len(chunks))
        for chunk in chunks:
            chunked += struct.pack("<i", len(chunk)) + chunk
        self.assertEqual(try_parse_fdg_frame(chunked[:20]), None)
        self.assertEqual(try_parse_fdg_frame(chunked), (payload, len(chunked)))

    def test_level_zero_is_unknown_not_current_zero_percent(self):
        device = FlydigiServiceDevice("Pad", "dw4", "uid", 1, 2, 0, True)
        self.assertIsNone(device.battery_percent)
        self.assertFalse(device.charging)

    def test_a_service_error_code_is_rejected(self):
        with self.assertRaises(Exception):
            parse_ipc_response(ipc_response(device_bytes(), code=5))


class HandlerTests(unittest.TestCase):
    def test_only_flydigi_identity_matches_not_generic_xbox(self):
        handler = FlydigiXInputHandler(FakeService())
        self.assertTrue(handler.match(fly_group()))
        generic = HidGroup(
            "USB\\VID_045E&PID_028E\\XBOX360",
            0x045E,
            0x028E,
            ({"product_string": "Xbox 360 Controller for Windows", "path": FLY_PATH},),
        )
        self.assertFalse(handler.match(generic))

    def test_service_reading_is_a_gamepad_with_medium_confidence(self):
        service = FakeService([FlydigiServiceDevice(
            "Controller (Flydigi Direwolf 4)", "dw4", "uid", 1, 2, 4, True
        )])
        reading = FlydigiXInputHandler(service).read(fly_group(), None, 2.0)
        self.assertEqual(reading.percent, 80)
        self.assertFalse(reading.charging)
        self.assertEqual(reading.confidence.value, "medium")
        self.assertEqual(reading.name, "Flydigi Direwolf 4")
        self.assertEqual(reading.source_node_id, FLY_PATH.decode("ascii"))
        self.assertIn("档位 4", reading.note)
        self.assertTrue(FLY_GROUP.endswith("FLYDIGI_DIREWOLF_4"))

    def test_missing_service_keeps_gamepad_online_without_a_percentage(self):
        for error, needle in (
            (FlydigiServiceUnavailable("missing"), "未检测到飞智空间站"),
            (FlydigiServiceBusy("busy"), "退出飞智空间站"),
        ):
            with self.subTest(error=type(error).__name__):
                reading = FlydigiXInputHandler(FakeService(error=error)).read(
                    fly_group(), None, 2.0
                )
                self.assertTrue(reading.online_only)
                self.assertIsNone(reading.percent)
                self.assertIn(needle, reading.note)


class ListingBackend:
    def __init__(self, entries):
        self.entries = list(entries)

    def enumerate_devices(self):
        return list(self.entries)


class FakeResolver:
    def resolve(self, entries):
        return {bytes(entry["path"]): FLY_GROUP for entry in entries}


class ProviderIntegrationTests(unittest.TestCase):
    def make_provider(self, service):
        entries = [dict(fly_group().entries[0])]
        return Hid24GBatteryProvider(
            backend=ListingBackend(entries),
            handlers=[FlydigiXInputHandler(service)],
            group_resolver=FakeResolver(),
            first_read_delay=2.0,
            fallback_interval=45.0,
            timeout=0.1,
        )

    def test_without_space_station_the_gamepad_is_still_discovered_online(self):
        provider = self.make_provider(FakeService(error=FlydigiServiceUnavailable("missing")))
        waiting = provider.poll(1000.0)
        self.assertEqual(len(waiting), 1)
        self.assertEqual(waiting[0].device_kind, DeviceKind.GAMEPAD)
        self.assertTrue(waiting[0].is_connected)
        self.assertIsNone(waiting[0].battery_percent)

        record = provider.poll(1002.0)[0]
        self.assertEqual(record.device_key, f"hid24g:045E:028E:{FLY_GROUP}")
        self.assertEqual(record.device_kind, DeviceKind.GAMEPAD)
        self.assertEqual(record.display_name, "Flydigi Direwolf 4")
        self.assertTrue(record.is_connected)
        self.assertIsNone(record.battery_percent)
        self.assertIn("未检测到飞智空间站", record.note)
        self.assertEqual(provider.next_due(1002.0), 1047.0)

    def test_with_space_station_the_gamepad_gets_its_level(self):
        service = FakeService([FlydigiServiceDevice(
            "Controller (Flydigi Direwolf 4)", "dw4", "uid", 1, 2, 4, True
        )])
        provider = self.make_provider(service)
        provider.poll(1000.0)
        record = provider.poll(1002.0)[0]
        self.assertTrue(record.is_connected)
        self.assertEqual(record.battery_percent, 80)
        self.assertFalse(record.charging)
        self.assertEqual(record.confidence.value, "medium")
        self.assertEqual(service.calls, [0.5])


if __name__ == "__main__":
    unittest.main()
