"""Provider registry.

The shipped build exposes one auto-discovering facade.  The legacy HFP provider
remains importable for protocol reference only; all 2.4G vendor parsing has
left the core and is supplied by external profiles or bridge providers.
"""

from __future__ import annotations

from tray_hub.battery.provider import UnifiedBatteryProvider

from .base import Provider, ProviderInfo
from .headset import HeadsetProvider


def default_providers() -> list[Provider]:
    """The providers shipped with this build, in display order."""
    return [UnifiedBatteryProvider()]


__all__ = [
    "HeadsetProvider",
    "Provider",
    "ProviderInfo",
    "UnifiedBatteryProvider",
    "default_providers",
]
