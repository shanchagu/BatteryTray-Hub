"""Optional external bridge providers for local tools/services.

A bridge is any external Python module dropped into the ``bridges/`` directory
that exports ``create_provider()`` (or ``create_source()``) and returns an
object implementing :class:`ExternalBridgeProvider`.  The built-in HID engine
does not import vendor libraries; a bridge may talk to a vendor's already
installed local service and publish the same :class:`UnifiedDeviceBattery`
records.  One bad bridge module is logged and skipped; it never blocks HFP,
BLE or the HID rule engine.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import sys
from pathlib import Path
from typing import Protocol, runtime_checkable

from .aggregator import BatterySource
from .models import BatteryTransport


@runtime_checkable
class ExternalBridgeProvider(Protocol):
    """Contract for optional bridges such as local vendor service adapters."""

    id: str
    transport: BatteryTransport

    def poll(self, now: float, *, force: bool = False) -> list:
        ...

    def topology_signature(self) -> tuple[object, ...]:
        ...

    def next_due(self, now: float) -> float | None:
        ...

    def close(self) -> None:
        ...


def default_bridges_dir() -> Path:
    override = os.environ.get("BATTERY_HUB_BRIDGES")
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "bridges"
    return Path(__file__).resolve().parents[2] / "bridges"


def _looks_like_source(value: object) -> bool:
    if not hasattr(value, "poll") or not callable(getattr(value, "poll")):
        return False
    if not isinstance(getattr(value, "id", None), str) or not getattr(value, "id"):
        return False
    transport = getattr(value, "transport", None)
    return isinstance(transport, BatteryTransport)


def load_external_bridges(
    directory: Path, logger: logging.Logger | None = None
) -> list[BatterySource]:
    """Import ``*.py`` bridge modules from an external directory.

    Every file is isolated.  A module must export ``create_provider()`` or
    ``create_source()``; the returned object must expose id, transport, poll(),
    topology_signature(), next_due() and close().  The directory is not
    packaged with any vendor implementation.
    """
    log = logger or logging.getLogger("BatteryTrayHub.battery.bridges")
    sources: list[BatterySource] = []
    root = Path(directory)
    if not root.is_dir():
        return sources
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    for path in sorted(root.glob("*.py")):
        if path.name.startswith("_"):
            continue
        module_name = f"battery_bridge_{path.stem}"
        try:
            spec = importlib.util.spec_from_file_location(module_name, path)
            if spec is None or spec.loader is None:
                raise ImportError("cannot create import spec")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            factory = getattr(module, "create_provider", None) or getattr(
                module, "create_source", None
            )
            if not callable(factory):
                raise AttributeError("missing create_provider()/create_source()")
            source = factory()
            if not _looks_like_source(source):
                raise TypeError(
                    "factory must return an object with id, transport and poll()"
                )
            missing = [
                name
                for name in ("topology_signature", "next_due", "close")
                if not callable(getattr(source, name, None))
            ]
            if missing:
                raise TypeError("bridge is missing " + ", ".join(missing))
            sources.append(source)
            log.info("battery[bridges] loaded %s as %s", path.name, source.id)
        except Exception as exc:
            log.warning("battery[bridges] ignoring %s: %s", path.name, exc)
    return sources
