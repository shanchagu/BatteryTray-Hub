"""Merge channel samples into exactly one record per physical device."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timezone
from typing import Protocol

from ..models import DeviceKind, clean_percent
from .models import (
    BatteryConfidence,
    BatteryConnectionState,
    BatteryStatusReason,
    BatteryTransport,
    UnifiedDeviceBattery,
)


class BatterySource(Protocol):
    id: str
    transport: BatteryTransport

    def poll(self, now: float, *, force: bool = False) -> list[UnifiedDeviceBattery]:
        ...

    def topology_signature(self) -> tuple[object, ...]:
        ...

    def next_due(self, now: float) -> float | None:
        ...

    def close(self) -> None:
        ...


_EPOCH = datetime.min.replace(tzinfo=timezone.utc)


def _timestamp(record: UnifiedDeviceBattery) -> datetime:
    return record.last_updated_utc or _EPOCH


def _reading_rank(record: UnifiedDeviceBattery) -> tuple[int, int, datetime, int]:
    # A current reading beats an offline/high-confidence placeholder.  Among
    # current readings BLE active notifications (High) beat the HFP cache
    # (Medium); recency breaks ties.
    transport_priority = {
        BatteryTransport.BluetoothBle: 3,
        BatteryTransport.BluetoothHfp: 2,
        BatteryTransport.BluetoothHid: 2,
        BatteryTransport.Dongle24G: 1,
        BatteryTransport.UsbWired: 1,
    }[record.transport]
    return (
        (
            3
            if record.is_connected and record.battery_percent is not None
            else (2 if record.is_connected else 0)
        ),
        record.confidence.rank,
        _timestamp(record),
        transport_priority,
    )


class BatteryAggregator:
    """Collect channel providers, deduplicate and arbitrate conflicts.

    Bluetooth channels share ``bluetooth:<normalized MAC>`` as their key, so
    HFP nodes, A2DP nodes and a GATT Battery Service for one headset collapse
    into one record.  2.4G keys contain VID, PID and the physical receiver
    instance path, so identical receivers on different USB ports stay apart.
    """

    def __init__(self, sources: list[BatterySource], logger: logging.Logger | None = None) -> None:
        self.sources = tuple(sources)
        self.logger = logger or logging.getLogger("BatteryTrayHub.battery.aggregator")
        self._last_by_source: dict[str, list[UnifiedDeviceBattery]] = {}
        self._last_records: list[UnifiedDeviceBattery] = []
        self._force_refresh = False

    def request_refresh(self) -> None:
        self._force_refresh = True

    def poll(self, now: float, *, force: bool = False) -> list[UnifiedDeviceBattery]:
        force = bool(force or self._force_refresh)
        self._force_refresh = False
        grouped: dict[str, list[UnifiedDeviceBattery]] = {}
        for index, source in enumerate(self.sources):
            source_id = str(getattr(source, "id", f"source-{index}"))
            try:
                records = list(source.poll(now, force=force))
            except Exception:
                self.logger.exception("battery source %s failed", source_id)
                records = [
                    replace(
                        record,
                        battery_percent=None,
                        confidence=BatteryConfidence.Low,
                        connection_state=BatteryConnectionState.Disconnected,
                        status_reason=BatteryStatusReason.Unsupported,
                        note="电量采集器异常，等待下次扫描",
                    )
                    for record in self._last_by_source.get(source_id, [])
                ]
            valid: list[UnifiedDeviceBattery] = []
            for record in records:
                if not isinstance(record, UnifiedDeviceBattery):
                    self.logger.warning(
                        "battery source %s returned a non-record: %r", source_id, record
                    )
                    continue
                percent = clean_percent(record.battery_percent)
                connected = bool(record.is_connected)
                if record.battery_percent is not None and percent is None:
                    record = replace(
                        record,
                        battery_percent=None,
                        confidence=BatteryConfidence.Low,
                        status_reason=BatteryStatusReason.Unsupported,
                    )
                if not connected:
                    percent = None
                    record = replace(
                        record,
                        battery_percent=None,
                        confidence=BatteryConfidence.Low,
                        status_reason=BatteryStatusReason.Disconnected,
                    )
                valid.append(
                    replace(
                        record,
                        battery_percent=percent,
                        confidence=(
                            record.confidence
                            if connected and percent is not None
                            else BatteryConfidence.Low
                        ),
                    )
                )
            self._last_by_source[source_id] = valid
            for record in valid:
                grouped.setdefault(record.device_key, []).append(record)

        merged: list[UnifiedDeviceBattery] = []
        for logical_key, records in sorted(grouped.items()):
            merged.extend(self._merge_group(logical_key, records))
        self._last_records = merged
        return merged

    def _merge_group(
        self, logical_key: str, records: list[UnifiedDeviceBattery]
    ) -> list[UnifiedDeviceBattery]:
        online = [record for record in records if record.is_connected]
        if logical_key.startswith("bluetooth:"):
            # HFP/BLE are two views of one Bluetooth device, never two cards.
            if online:
                return [self._merge(online)]
            return [max(records, key=self._offline_rank)]
        if online:
            # Identical 2.4G receivers without serials can be online at once.
            # Each physical session (USB instance/path) gets its own card, while
            # every offline shadow of the same LogicalKey is discarded.
            by_session: dict[str, list[UnifiedDeviceBattery]] = {}
            for record in online:
                session = record.session_key or record.source_node_id or record.device_key
                by_session.setdefault(session, []).append(record)
            return [
                self._merge(by_session[session])
                for session in sorted(by_session)
            ]
        # No online device: keep one newest historical record per LogicalKey.
        return [max(records, key=self._offline_rank)]

    @staticmethod
    def _offline_rank(record: UnifiedDeviceBattery) -> tuple[datetime, int]:
        return (_timestamp(record), record.confidence.rank)

    @staticmethod
    def _merge(records: list[UnifiedDeviceBattery]) -> UnifiedDeviceBattery:
        if len(records) == 1:
            return records[0]
        winner = max(records, key=_reading_rank)
        # The same Bluetooth device can be HFP-emitted (HEADSET) and BLE-emitted
        # (OTHER when no HFP is present).  Keep the most specific device kind
        # across channels so the displayed category and id do not flip with
        # whichever channel happens to be faster.
        specific_kinds = [r.device_kind for r in records if r.device_kind is not DeviceKind.OTHER]
        kind = specific_kinds[0] if specific_kinds else winner.device_kind
        display_name = winner.display_name
        if not display_name or display_name in {"蓝牙音频设备", "BLE 设备"}:
            for record in records:
                if record.display_name:
                    display_name = record.display_name
                    break
        return replace(winner, device_kind=kind, display_name=display_name)

    def snapshot(self) -> list[UnifiedDeviceBattery]:
        return list(self._last_records)

    def topology_signature(self) -> tuple[object, ...]:
        parts: list[object] = []
        for index, source in enumerate(self.sources):
            try:
                parts.append(
                    (str(getattr(source, "id", f"source-{index}")), source.topology_signature())
                )
            except Exception:
                parts.append((str(getattr(source, "id", f"source-{index}")), ("error",)))
        return tuple(parts)

    def next_due(self, now: float) -> float | None:
        due: list[float] = []
        for source in self.sources:
            try:
                value = source.next_due(now)
            except Exception:
                continue
            if value is not None:
                due.append(float(value))
        return min(due) if due else None

    def close(self) -> None:
        for source in self.sources:
            try:
                source.close()
            except Exception:
                self.logger.exception(
                    "closing battery source %s failed", getattr(source, "id", "?")
                )
