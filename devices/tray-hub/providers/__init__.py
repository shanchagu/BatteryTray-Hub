"""Provider registry.

Adding a headset, gamepad or a second mouse only needs a class implementing
``Provider`` here; the scheduler, menu and tray icon need no changes.
"""

from __future__ import annotations

from .base import Provider, ProviderInfo
from .headset import HeadsetProvider
from .keyboard import KeyboardProvider
from .mouse import MouseProvider


def default_providers() -> list[Provider]:
    """The providers shipped with this build, in display order."""
    return [MouseProvider(), KeyboardProvider(), HeadsetProvider()]


__all__ = [
    "HeadsetProvider",
    "KeyboardProvider",
    "MouseProvider",
    "Provider",
    "ProviderInfo",
    "default_providers",
]
