"""Unified auto-discovered battery layer for the tray hub."""

from .aggregator import BatteryAggregator, BatterySource
from .ble import BleBatteryProvider
from .bluetooth_hfp import BluetoothHfpBatteryProvider
from .hid_24g import Hid24GBatteryProvider
from .models import (
    BatteryConfidence,
    BatteryTransport,
    UnifiedDeviceBattery,
)
from .provider import UnifiedBatteryProvider, default_battery_sources

__all__ = [
    "BatteryAggregator",
    "BatteryConfidence",
    "BatterySource",
    "BatteryTransport",
    "BleBatteryProvider",
    "BluetoothHfpBatteryProvider",
    "Hid24GBatteryProvider",
    "UnifiedBatteryProvider",
    "UnifiedDeviceBattery",
    "default_battery_sources",
]
