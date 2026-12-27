"""Hub-facing adapter for the unified battery aggregator."""

from __future__ import annotations

import importlib.util
import hashlib
import logging
import os
from pathlib import Path

from ..models import DeviceObservation
from .aggregator import BatteryAggregator, BatterySource
from .ble import BleBatteryProvider
from .bluetooth_hfp import BluetoothHfpBatteryProvider
from .bridge import default_bridges_dir, load_external_bridges
from .hid_24g import Hid24GBatteryProvider

PROVIDER_ID = "unified"


def _ble_requested(value: bool | None = None) -> bool:
    if value is not None:
        return bool(value)
    return os.environ.get("BATTERY_HUB_BLE", "").strip().casefold() in {
        "1",
        "true",
        "yes",
        "on",
    }


def default_battery_sources(
    *,
    logger: logging.Logger | None = None,
    enable_ble: bool | None = None,
    bridge_dir: Path | None = None,
    poll_seconds: float | None = None,
) -> list[BatterySource]:
    """HFP + generic HID profiles; external bridges and BLE are optional."""
    interval = (
        {"fallback_interval": float(poll_seconds)}
        if poll_seconds is not None
        else {}
    )
    sources: list[BatterySource] = [
        BluetoothHfpBatteryProvider(logger=logger, **interval),
        Hid24GBatteryProvider(logger=logger, **interval),
    ]
    sources.extend(
        load_external_bridges(
            Path(bridge_dir) if bridge_dir is not None else default_bridges_dir(),
            logger,
        )
    )
    if _ble_requested(enable_ble):
        if importlib.util.find_spec("bleak") is None:
            log = logger or logging.getLogger("BatteryTrayHub.battery")
            log.warning(
                "BATTERY_HUB_BLE is enabled but bleak is not installed; "
                "BLE channel skipped (install requirements-ble.txt)"
            )
        else:
            sources.append(BleBatteryProvider(logger=logger, **interval))
    return sources


class UnifiedBatteryProvider:
    """Existing Hub Provider facade built on :class:`BatteryAggregator`."""

    id = PROVIDER_ID

    @property
    def info(self):
        # Lazy import avoids a cycle: providers.__init__ imports this facade,
        # while the facade is part of tray_hub.battery.  Resolving it on first
        # use also keeps the battery layer independent of the Hub adapter.
        from providers.base import ProviderInfo

        return ProviderInfo(
            PROVIDER_ID, "自动设备电量（HFP / 外部 HID Profile / BLE / 桥接）"
        )

    def __init__(
        self,
        aggregator: BatteryAggregator | None = None,
        *,
        logger: logging.Logger | None = None,
        sources: list[BatterySource] | None = None,
        poll_seconds: float | None = None,
    ) -> None:
        self.logger = logger or logging.getLogger("BatteryTrayHub.battery")
        if aggregator is not None:
            self.aggregator = aggregator
        else:
            self.aggregator = BatteryAggregator(
                (
                    list(sources)
                    if sources is not None
                    else default_battery_sources(
                        logger=logger,
                        poll_seconds=poll_seconds,
                    )
                ),
                logger=self.logger,
            )

    def poll(self, now: float) -> list[DeviceObservation]:
        observations: list[DeviceObservation] = []
        by_logical: dict[str, list] = {}
        for record in self.aggregator.poll(now):
            by_logical.setdefault(record.logical_key, []).append(record)
        for logical_key in sorted(by_logical):
            records = by_logical[logical_key]
            # The base row id is the logical key (stable across USB ports).
            # Only genuinely simultaneous online sessions receive a session
            # suffix; offline shadows were already removed by the aggregator.
            for index, record in enumerate(records):
                row_id = record.hub_id
                if index > 0:
                    session = record.session_key or record.source_node_id or str(index)
                    digest = hashlib.sha1(session.encode("utf-8")).hexdigest()[:8]
                    row_id = f"{row_id}#{digest}"
                observations.append(
                    DeviceObservation(
                        id=row_id,
                        name=record.display_name,
                        kind=record.device_kind,
                        percent=(
                            record.battery_percent if record.is_connected else None
                        ),
                        charging=record.charging,
                        transport=record.transport.label,
                        present=record.is_connected,
                        note=record.note,
                        online_only=(
                            record.is_connected and record.battery_percent is None
                        ),
                        status_reason=record.status_reason.value,
                        logical_key=record.logical_key,
                        session_key=record.session_key,
                        recognized=record.recognized,
                    )
                )
        return observations

    def topology_signature(self) -> tuple[object, ...]:
        return self.aggregator.topology_signature()

    def next_due(self, now: float) -> float | None:
        return self.aggregator.next_due(now)

    def request_refresh(self) -> None:
        self.aggregator.request_refresh()

    def set_poll_interval(self, seconds: float, now: float | None = None) -> None:
        """Propagate a new device-query interval to built-in battery sources."""
        for source in self.aggregator.sources:
            setter = getattr(source, "set_fallback_interval", None)
            if setter is None:
                continue
            try:
                setter(float(seconds), now)
            except Exception:
                self.logger.exception(
                    "updating poll interval for source %s failed",
                    getattr(source, "id", "?"),
                )

    def close(self) -> None:
        self.aggregator.close()
