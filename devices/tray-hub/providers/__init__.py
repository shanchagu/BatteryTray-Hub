"""Provider registry.

The shipped build exposes one auto-discovering facade.  The older per-model
providers remain importable for protocol reference and rollback, but are no
longer registered separately because that would duplicate devices now owned
by the unified battery layer.
"""

from __future__ import annotations

from tray_hub.battery.provider import UnifiedBatteryProvider

from .base import Provider, ProviderInfo
from .headset import HeadsetProvider
from .keyboard import KeyboardProvider
from .mouse import MouseProvider


def default_providers() -> list[Provider]:
    """The providers shipped with this build, in display order."""
    return [UnifiedBatteryProvider()]


__all__ = [
    "HeadsetProvider",
    "KeyboardProvider",
    "MouseProvider",
    "Provider",
    "ProviderInfo",
    "UnifiedBatteryProvider",
    "default_providers",
]
