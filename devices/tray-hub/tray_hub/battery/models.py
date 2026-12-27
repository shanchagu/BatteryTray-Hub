"""Unified battery records shared by all discovery channels."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from ..models import DeviceKind


class BatteryTransport(str, Enum):
    """The channel that currently supplies (or last supplied) a reading."""

    BluetoothHfp = "bluetooth_hfp"
    BluetoothBle = "bluetooth_ble"
    BluetoothHid = "bluetooth_hid"
    Dongle24G = "dongle_24g"
    UsbWired = "usb_wired"

    @property
    def label(self) -> str:
        return {
            BatteryTransport.BluetoothHfp: "蓝牙 HFP",
            BatteryTransport.BluetoothBle: "蓝牙 BLE",
            BatteryTransport.BluetoothHid: "蓝牙 HID",
            BatteryTransport.Dongle24G: "2.4G 接收器",
            BatteryTransport.UsbWired: "USB 有线",
        }[self]


class BatteryConfidence(str, Enum):
    """How much trust a channel's reading deserves."""

    High = "high"
    Medium = "medium"
    Low = "low"

    @property
    def rank(self) -> int:
        return {BatteryConfidence.High: 3, BatteryConfidence.Medium: 2, BatteryConfidence.Low: 1}[self]


class BatteryConnectionState(str, Enum):
    """Whether the physical device is currently connected."""

    Connected = "Connected"
    Disconnected = "Disconnected"


class BatteryStatusReason(str, Enum):
    """Why a record does or does not have a current battery percentage."""

    Ok = "Ok"
    NoProfile = "NoProfile"
    Unsupported = "Unsupported"
    Disconnected = "Disconnected"


@dataclass(frozen=True)
class UnifiedDeviceBattery:
    """One physical device after PnP nodes and channels have been merged.

    A channel provider returns this record too.  Connection state and battery
    availability are independent: a connected HID device without a matching
    profile is ``Connected`` with ``battery_percent=None`` and
    ``status_reason=NoProfile``.  A matched profile that fails to produce a
    valid reading uses ``Unsupported``.  Disconnected devices keep their
    identity and ``last_updated_utc`` but expose no current percentage.
    """

    device_key: str
    display_name: str
    transport: BatteryTransport
    battery_percent: int | None
    confidence: BatteryConfidence
    connection_state: BatteryConnectionState
    status_reason: BatteryStatusReason
    last_updated_utc: datetime | None
    source_node_id: str
    device_kind: DeviceKind = DeviceKind.OTHER
    charging: bool | None = None
    note: str = ""
    primary_node_id: str = ""
    adapter_id: str = ""
    session_key: str = ""
    recognized: bool = True

    @property
    def logical_key(self) -> str:
        """Stable list/persistence identity; ``session_key`` is only the handle."""
        return self.device_key

    @property
    def is_connected(self) -> bool:
        return self.connection_state is BatteryConnectionState.Connected

    @property
    def hub_id(self) -> str:
        """Stable id passed to the existing tray hub.

        Classic Bluetooth headsets keep the pre-unified ``headset:<MAC>`` id so
        existing pins and alert hysteresis survive the upgrade.  Other devices
        use the unified key and therefore never collide across channels.
        """
        if self.device_key.startswith("bluetooth:"):
            return f"headset:{self.device_key.removeprefix('bluetooth:')}"
        return f"battery:{self.device_key}"
