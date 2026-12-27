"""Optional BLE GATT Battery Service bypass (0x180F / 0x2A19).

The default build does not install a BLE stack.  Set ``BATTERY_HUB_BLE=1`` and
install the optional ``bleak`` requirement to enable this channel.  It scans
for advertisements that list the Battery Service, then performs a short active
read of the Battery Level characteristic.  This is deliberately opt-in: unlike
the cached HFP property it opens a temporary BLE connection to the device.

The provider talks to a small backend protocol, so dedup/priority/disconnect
behaviour is fully testable without a radio.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

from ..models import DeviceKind
from .models import (
    BatteryConfidence,
    BatteryConnectionState,
    BatteryStatusReason,
    BatteryTransport,
    UnifiedDeviceBattery,
)

PROVIDER_ID = "bluetooth-ble"
BATTERY_SERVICE_UUID = "0000180F-0000-1000-8000-00805F9B34FB"
BATTERY_LEVEL_UUID = "00002A19-0000-1000-8000-00805F9B34FB"
WAITING_NOTE = "已发现，等待首次读取"
GATT_UNAVAILABLE_NOTE = "BLE GATT 0x180F/0x2A19 不可用"
NOT_ADVERTISING_NOTE = "BLE 未广播或已断开"
FIRST_READ_DELAY_SECONDS = 2.0
FALLBACK_INTERVAL_SECONDS = 45.0


def normalize_ble_address(value: str) -> str | None:
    text = re.sub(r"[^0-9A-F]", "", value.upper())
    return text if len(text) == 12 else None


def _is_battery_service(uuid: object) -> bool:
    text = str(uuid).strip().upper()
    return text == BATTERY_SERVICE_UUID or text == "180F"


def _address_key(address: str) -> str:
    return f"bluetooth:{address}"


@dataclass(frozen=True)
class BleDevice:
    address: str
    name: str
    service_uuids: tuple[str, ...] = ()
    native_address: str = ""

    @property
    def advertises_battery(self) -> bool:
        return any(_is_battery_service(item) for item in self.service_uuids)


@dataclass(frozen=True)
class BleReading:
    percent: int | None
    note: str = ""
    source_node_id: str = ""


class BleBackend(Protocol):
    def discover(self) -> list[BleDevice]:
        ...

    def read_battery(self, address: str) -> BleReading:
        ...


class BleakBackend:
    """Lazy ``bleak`` backend; importing this class does not require bleak."""

    def __init__(self, scan_timeout: float = 2.0, connect_timeout: float = 5.0) -> None:
        self.scan_timeout = float(scan_timeout)
        self.connect_timeout = float(connect_timeout)

    def discover(self) -> list[BleDevice]:
        try:
            from bleak import BleakScanner
        except ImportError as exc:  # pragma: no cover - depends on optional install
            raise RuntimeError(
                "BLE 通道需要可选依赖 bleak；请安装 requirements-ble.txt"
            ) from exc
        return asyncio.run(self._discover(BleakScanner))

    async def _discover(self, scanner_type) -> list[BleDevice]:  # pragma: no cover - hardware
        try:
            found = await scanner_type.discover(
                timeout=self.scan_timeout, return_adv=True
            )
        except TypeError:
            devices = await scanner_type.discover(timeout=self.scan_timeout)
            found = {device.address: (device, None) for device in devices}
        result: list[BleDevice] = []
        for address, value in found.items():
            try:
                device, advertisement = value
            except (TypeError, ValueError):
                device, advertisement = value, None
            address_text = normalize_ble_address(str(getattr(device, "address", address)))
            if address_text is None:
                continue
            raw_uuids = getattr(advertisement, "service_uuids", ()) if advertisement else ()
            result.append(
                BleDevice(
                    address=address_text,
                    name=str(getattr(device, "name", "") or "").strip(),
                    service_uuids=tuple(str(item) for item in raw_uuids),
                    native_address=str(getattr(device, "address", address)),
                )
            )
        return result

    def read_battery(self, address: str) -> BleReading:
        try:
            from bleak import BleakClient
        except ImportError as exc:  # pragma: no cover - optional install
            raise RuntimeError("BLE 通道需要可选依赖 bleak") from exc
        return asyncio.run(self._read(BleakClient, address))

    async def _read(self, client_type, address: str) -> BleReading:  # pragma: no cover - hardware
        display = f"{address[0:2]}:{address[2:4]}:{address[4:6]}:{address[6:8]}:{address[8:10]}:{address[10:12]}"
        try:
            async with client_type(address, timeout=self.connect_timeout) as client:
                raw = await client.read_gatt_char(BATTERY_LEVEL_UUID)
            percent = int(raw[0]) if raw and 0 <= int(raw[0]) <= 100 else None
            if percent is None:
                return BleReading(None, GATT_UNAVAILABLE_NOTE, f"ble:{display}")
            return BleReading(percent, "", f"ble:{display}")
        except Exception as exc:
            return BleReading(None, f"{GATT_UNAVAILABLE_NOTE}（{exc}）", f"ble:{display}")


@dataclass
class _BleState:
    device: BleDevice
    percent: int | None = None
    is_connected: bool = False
    last_updated_utc: datetime | None = None
    next_read_at: float | None = None
    note: str = ""
    source_node_id: str = ""
    unavailable_logged: bool = False


class BleBatteryProvider:
    """Optional channel provider for BLE Battery Service devices."""

    id = PROVIDER_ID
    transport = BatteryTransport.BluetoothBle

    def __init__(
        self,
        backend: BleBackend | None = None,
        *,
        logger: logging.Logger | None = None,
        first_read_delay: float = FIRST_READ_DELAY_SECONDS,
        fallback_interval: float = FALLBACK_INTERVAL_SECONDS,
    ) -> None:
        self.backend = backend or BleakBackend()
        self.logger = logger or logging.getLogger("BatteryTrayHub.battery.ble")
        self.first_read_delay = float(first_read_delay)
        self.fallback_interval = float(fallback_interval)
        self._states: dict[str, _BleState] = {}

    def set_fallback_interval(
        self, seconds: float, now: float | None = None
    ) -> None:
        self.fallback_interval = float(seconds)
        if now is None:
            return
        for state in self._states.values():
            if state.is_connected:
                state.next_read_at = now + self.fallback_interval

    @staticmethod
    def _sample(state: _BleState) -> UnifiedDeviceBattery:
        return UnifiedDeviceBattery(
            device_key=_address_key(state.device.address),
            display_name=state.device.name or "BLE 设备",
            transport=BatteryTransport.BluetoothBle,
            battery_percent=state.percent if state.is_connected else None,
            confidence=(
                BatteryConfidence.High if state.is_connected else BatteryConfidence.Low
            ),
            connection_state=(
                BatteryConnectionState.Connected
                if state.is_connected
                else BatteryConnectionState.Disconnected
            ),
            status_reason=(
                BatteryStatusReason.Ok
                if state.is_connected
                else BatteryStatusReason.Disconnected
            ),
            last_updated_utc=state.last_updated_utc,
            source_node_id=state.source_node_id or f"ble:{state.device.address}",
            device_kind=DeviceKind.OTHER,
            charging=None,
            note=state.note,
        )

    def _discover(self) -> list[BleDevice]:
        devices: dict[str, BleDevice] = {}
        for device in self.backend.discover():
            address = normalize_ble_address(device.address)
            if address is None or not device.advertises_battery:
                continue
            devices[address] = BleDevice(
                address,
                device.name,
                device.service_uuids,
                device.native_address or device.address,
            )
        return sorted(devices.values(), key=lambda item: item.address)

    def poll(self, now: float, *, force: bool = False) -> list[UnifiedDeviceBattery]:
        try:
            discovered = {item.address: item for item in self._discover()}
        except Exception as exc:
            self.logger.warning("battery[ble] discovery failed: %s", exc)
            return [
                UnifiedDeviceBattery(
                    device_key=_address_key(state.device.address),
                    display_name=state.device.name or "BLE 设备",
                    transport=BatteryTransport.BluetoothBle,
                    battery_percent=None,
                    confidence=BatteryConfidence.Low,
                    connection_state=BatteryConnectionState.Disconnected,
                    status_reason=BatteryStatusReason.Unsupported,
                    last_updated_utc=state.last_updated_utc,
                    source_node_id=state.source_node_id or f"ble:{state.device.address}",
                    device_kind=DeviceKind.OTHER,
                    charging=None,
                    note=f"BLE 扫描失败：{exc}",
                )
                for _, state in sorted(self._states.items())
            ]

        now_utc = datetime.fromtimestamp(now, tz=timezone.utc)
        for address, device in discovered.items():
            previous = self._states.get(address)
            if previous is None:
                self._states[address] = _BleState(
                    device=device,
                    next_read_at=now + self.first_read_delay,
                    note=WAITING_NOTE,
                    source_node_id=f"ble:{address}",
                )
                self.logger.info(
                    "battery[ble] discovered key=%s source=ble:%s",
                    _address_key(address),
                    address,
                )
                continue
            previous.device = device
            if not previous.is_connected and previous.next_read_at is None:
                previous.next_read_at = now

        for address, state in self._states.items():
            if address not in discovered:
                state.percent = None
                state.is_connected = False
                state.next_read_at = None
                state.note = NOT_ADVERTISING_NOTE
                state.unavailable_logged = False
                continue
            due = state.next_read_at is None or now >= state.next_read_at
            if not (force or due):
                continue
            before = state.percent if state.is_connected else None
            try:
                reading = self.backend.read_battery(
                    state.device.native_address or address
                )
            except Exception as exc:
                reading = BleReading(None, f"BLE 读取失败：{exc}", state.source_node_id)
            state.next_read_at = now + self.fallback_interval
            if reading.source_node_id:
                state.source_node_id = reading.source_node_id
            if reading.percent is not None:
                state.percent = reading.percent
                state.is_connected = True
                state.last_updated_utc = now_utc
                state.note = reading.note
                state.unavailable_logged = False
                if before != reading.percent:
                    self.logger.info(
                        "battery[ble] updated key=%s source=%s percent=%s",
                        _address_key(address),
                        state.source_node_id,
                        reading.percent,
                    )
            else:
                state.percent = None
                state.is_connected = False
                state.note = reading.note or GATT_UNAVAILABLE_NOTE
                if not state.unavailable_logged:
                    self.logger.info(
                        "battery[ble] unavailable key=%s source=%s reason=%s",
                        _address_key(address),
                        state.source_node_id,
                        state.note,
                    )
                    state.unavailable_logged = True

        return [self._sample(state) for _, state in sorted(self._states.items())]

    def topology_signature(self) -> tuple[object, ...]:
        try:
            return tuple(
                (item.address, item.advertises_battery)
                for item in self._discover()
            )
        except Exception:
            return (("error",),)

    def next_due(self, now: float) -> float | None:
        due = [
            state.next_read_at
            for state in self._states.values()
            if state.next_read_at is not None
        ]
        return min(due) if due else None

    def close(self) -> None:
        """No persistent BLE client is kept between polls."""
