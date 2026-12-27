"""Unified auto-discovered battery layer for the tray hub."""

from .aggregator import BatteryAggregator, BatterySource
from .ble import BleBatteryProvider
from .bluetooth_hfp import BluetoothHfpBatteryProvider
from .bridge import ExternalBridgeProvider, load_external_bridges
from .hid_24g import Hid24GBatteryProvider
from .models import (
    BatteryConfidence,
    BatteryConnectionState,
    BatteryStatusReason,
    BatteryTransport,
    UnifiedDeviceBattery,
)
from .profiles import BatteryProfile, ProfileStore
from .provider import UnifiedBatteryProvider, default_battery_sources

__all__ = [
    "BatteryAggregator",
    "BatteryConfidence",
    "BatteryConnectionState",
    "BatterySource",
    "BatteryStatusReason",
    "BatteryTransport",
    "BatteryProfile",
    "BleBatteryProvider",
    "BluetoothHfpBatteryProvider",
    "ExternalBridgeProvider",
    "Hid24GBatteryProvider",
    "ProfileStore",
    "UnifiedBatteryProvider",
    "UnifiedDeviceBattery",
    "default_battery_sources",
    "load_external_bridges",
]
