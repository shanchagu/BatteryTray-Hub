"""Provider contract: one collector per device family or transport."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from tray_hub.models import DeviceObservation


@dataclass(frozen=True)
class ProviderInfo:
    """Small identity block used for logging and diagnostics."""

    id: str
    label: str


@runtime_checkable
class Provider(Protocol):
    """Read-only battery collector.

    ``id`` must be stable across runs (it namespaces discovered device IDs).
    ``poll(now)`` returns one observation per known device, with
    ``present=False`` when a receiver/device is unplugged.  ``now`` is epoch
    seconds and only exists so providers can implement their own throttling.
    """

    id: str
    info: ProviderInfo

    def poll(self, now: float) -> list[DeviceObservation]:
        ...

    def topology_signature(self) -> tuple[object, ...]:
        """Cheap fingerprint that changes when hardware is plugged/unplugged."""
        ...
