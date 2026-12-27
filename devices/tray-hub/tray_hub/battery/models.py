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
    Dongle24G = "dongle_24g"

    @property
    def label(self) -> str:
        return {
            BatteryTransport.BluetoothHfp: "蓝牙 HFP",
            BatteryTransport.BluetoothBle: "蓝牙 BLE",
            BatteryTransport.Dongle24G: "2.4G 接收器",
        }[self]


class BatteryConfidence(str, Enum):
    """How much trust a channel's reading deserves."""

    High = "high"
    Medium = "medium"
    Low = "low"

    @property
    def rank(self) -> int:
        return {BatteryConfidence.High: 3, BatteryConfidence.Medium: 2, BatteryConfidence.Low: 1}[self]


@dataclass(frozen=True)
class UnifiedDeviceBattery:
    """One physical device after PnP nodes and channels have been merged.

    A channel provider returns this record too.  ``is_connected`` means "this
    record has a current, usable reading", not merely that a receiver is
    plugged in; disconnected, asleep or unreadable devices keep their identity
    and ``last_updated_utc`` but expose ``battery_percent=None``.
    """

    device_key: str
    display_name: str
    transport: BatteryTransport
    battery_percent: int | None
    confidence: BatteryConfidence
    is_connected: bool
    last_updated_utc: datetime | None
    source_node_id: str
    device_kind: DeviceKind = DeviceKind.OTHER
    charging: bool | None = None
    note: str = ""
    primary_node_id: str = ""
    adapter_id: str = ""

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
