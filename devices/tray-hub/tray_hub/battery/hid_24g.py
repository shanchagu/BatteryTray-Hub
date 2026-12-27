"""Generic HID discovery/read engine for external 2.4G battery profiles.

No vendor VID/PID, report layout or byte offset is defined in this module.
Profiles come from the external ``profiles/`` directory and describe the HID
usage, report id/type, query bytes, byte offset/mask/scale and valid range.
Devices without a matching profile are still discovered and reported as
Connected with no percentage (StatusReason=NoProfile); a profile that fails to
produce a valid reading is Connected with StatusReason=Unsupported.

The engine only owns transport, grouping, hot-plug state, scheduling, bounded
reads and handle cleanup.  Every HID handle is short-lived and closed in a
``finally`` block.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

import hid

from ..models import DeviceKind
from .models import (
    BatteryConfidence,
    BatteryConnectionState,
    BatteryStatusReason,
    BatteryTransport,
    UnifiedDeviceBattery,
)
from .profiles import BatteryProfile, ProfileStore, default_profiles_dir
from .windows_pnp import (
    PnpNode,
    enumerate_present_pnp,
    instance_id_from_hid_path,
)

PROVIDER_ID = "hid-24g"
FALLBACK_INTERVAL_SECONDS = 45.0
FIRST_READ_DELAY_SECONDS = 2.0
WAITING_NOTE = "已匹配 Profile，等待首次读取"
NO_PROFILE_NOTE = "已连接（无电量协议）"
REMOVED_NOTE = "HID 设备已移除"
ACCESS_DENIED_NOTE = "ERROR_ACCESS_DENIED：无法访问 HID 设备"
READ_FAILED_NOTE = "已连接（无电量协议；读取失败）"
_INVALID_SERIALS = {
    "",
    "0",
    "00000000",
    "000000000000",
    "FFFFFFFF",
    "FFFFFFFFFFFFFFFF",
    "1234567890",
    "N/A",
    "NA",
    "NONE",
    "NULL",
    "UNKNOWN",
}


def _path_text(path: bytes | str) -> str:
    if isinstance(path, bytes):
        return path.decode("ascii", errors="ignore")
    return str(path)


def _path_key(path: bytes | str) -> bytes:
    return path if isinstance(path, bytes) else path.encode("utf-8")


def _close(dev: object | None) -> None:
    if dev is None:
        return
    try:
        dev.close()  # type: ignore[attr-defined]
    except Exception:
        pass


def _flush(dev: object, length: int, limit: int = 64) -> None:
    for _ in range(limit):
        try:
            if not dev.read(length):  # type: ignore[attr-defined]
                return
        except OSError:
            return


def _is_access_denied(exc: OSError) -> bool:
    return getattr(exc, "winerror", None) == 5 or getattr(exc, "errno", None) == 13


def _find_usage(entries: tuple[dict, ...], page: int, usage: int) -> dict | None:
    for entry in entries:
        if entry.get("usage_page") == page and entry.get("usage") == usage:
            return entry
    return None


def _valid_serial(raw: object) -> str:
    text = " ".join(str(raw or "").strip().split())
    if not text or len(text) < 4 or len(text) > 128:
        return ""
    if text.upper() in _INVALID_SERIALS:
        return ""
    if len(set(text)) <= 2:
        return ""
    return text


class WindowsHidApi:
    def enumerate_devices(self) -> list[dict]:
        try:
            return list(hid.enumerate())
        except OSError:
            return []

    def open_device(self) -> object:
        return hid.device()


class HidGroupResolver(Protocol):
    def resolve(self, entries: list[dict]) -> dict[bytes, str]:
        ...


class WindowsHidGroupResolver:
    """Map every HID interface to its composite USB device instance."""

    def __init__(self, enumerator=None) -> None:
        self._enumerator = enumerator or enumerate_present_pnp

    def resolve(self, entries: list[dict]) -> dict[bytes, str]:
        nodes = tuple(self._enumerator())
        by_instance = {node.instance_id.upper(): node for node in nodes}
        result: dict[bytes, str] = {}
        for entry in entries:
            path = entry.get("path")
            if path is None:
                continue
            instance_id = instance_id_from_hid_path(path).upper()
            node: PnpNode | None = by_instance.get(instance_id)
            group = ""
            if node is not None:
                group = node.usb_instance_id or (
                    f"container:{node.container_id}" if node.container_id else ""
                )
            result[_path_key(path)] = group
        return result


@dataclass(frozen=True)
class HidGroup:
    group_id: str
    vendor_id: int
    product_id: int
    entries: tuple[dict, ...]


@dataclass(frozen=True)
class HidReading:
    percent: int | None
    charging: bool | None
    connected: bool
    note: str = ""
    source_node_id: str = ""
    name: str = ""
    status_reason: BatteryStatusReason = BatteryStatusReason.Ok
    confidence: BatteryConfidence = BatteryConfidence.High


class _ProfileHidReader:
    """Execute one profile's read-only query/report contract."""

    def read(
        self,
        group: HidGroup,
        profile: BatteryProfile,
        backend: WindowsHidApi,
        timeout: float,
    ) -> HidReading:
        target = _find_usage(group.entries, profile.usage_page, profile.usage)
        if target is None:
            return self._unsupported(
                "", "Profile 指定的目标 Usage 不存在于当前 HID 设备"
            )
        source = _path_text(target.get("path", ""))
        target_path = _path_key(target["path"])
        query = profile.query
        query_info = None
        if query is not None:
            query_info = _find_usage(group.entries, query.usage_page, query.usage)
            if query_info is None:
                return self._unsupported(
                    source, "Profile 指定的 query Usage 不存在于当前 HID 设备"
                )

        target_dev = None
        query_dev = None
        try:
            target_dev = backend.open_device()
            target_dev.open_path(target_path)  # type: ignore[attr-defined]
            target_dev.set_nonblocking(True)  # type: ignore[attr-defined]
            _flush(target_dev, 64)
            if profile.report_type == "input":
                _flush(target_dev, 8)

            if query is not None and query_info is not None:
                query_path = _path_key(query_info["path"])
                if query_path == target_path:
                    query_dev = target_dev
                else:
                    query_dev = backend.open_device()
                    query_dev.open_path(query_path)  # type: ignore[attr-defined]
                    query_dev.set_nonblocking(True)  # type: ignore[attr-defined]
                    _flush(query_dev, 64)
                if query.report_type == "feature":
                    query_dev.send_feature_report(query.data)  # type: ignore[attr-defined]
                else:
                    written = query_dev.write(query.data)  # type: ignore[attr-defined]
                    if not isinstance(written, int) or written < len(query.data):
                        return self._unsupported(
                            source,
                            f"query 写入长度不足（{written!r}/{len(query.data)}）",
                        )

            if profile.report_type == "feature":
                raw = bytes(
                    target_dev.get_feature_report(  # type: ignore[attr-defined]
                        profile.report_id, profile.report_length
                    )
                )
                value = self._extract(raw, profile)
                if value is None:
                    return self._unsupported(
                        source,
                        "Feature Report 未匹配签名字节，或电量不在合法区间",
                    )
                return HidReading(
                    value,
                    None,
                    True,
                    "",
                    source,
                    name=profile.name,
                    status_reason=BatteryStatusReason.Ok,
                    confidence=BatteryConfidence.High,
                )

            deadline = time.monotonic() + max(0.01, float(timeout))
            last_invalid = False
            while time.monotonic() < deadline:
                raw = bytes(target_dev.read(64))  # type: ignore[attr-defined]
                if not raw:
                    time.sleep(0.01)
                    continue
                value = self._extract(raw, profile)
                if value is not None:
                    return HidReading(
                        value,
                        None,
                        True,
                        "",
                        source,
                        name=profile.name,
                        status_reason=BatteryStatusReason.Ok,
                        confidence=BatteryConfidence.High,
                    )
                if profile.signature and raw.startswith(profile.signature):
                    last_invalid = True
            reason = (
                "Input Report 电量不在 profile 合法区间"
                if last_invalid
                else "等待匹配的 Input Report 超时"
            )
            return self._unsupported(source, reason)
        except OSError as exc:
            if _is_access_denied(exc):
                return self._unsupported(source, ACCESS_DENIED_NOTE, exc)
            return self._unsupported(source, f"设备访问失败：{exc}", exc)
        finally:
            if query_dev is not None and query_dev is not target_dev:
                _close(query_dev)
            _close(target_dev)

    @staticmethod
    def _unsupported(
        source: str, reason: str, exc: OSError | None = None
    ) -> HidReading:
        return HidReading(
            None,
            None,
            True,
            f"{READ_FAILED_NOTE}：{reason}",
            source,
            status_reason=BatteryStatusReason.Unsupported,
            confidence=BatteryConfidence.Low,
        )

    @staticmethod
    def _extract(raw: bytes, profile: BatteryProfile) -> int | None:
        if profile.signature and not raw.startswith(profile.signature):
            return None
        if profile.offset >= len(raw):
            return None
        scaled = (raw[profile.offset] & profile.mask) * profile.scale
        value = int(round(scaled))
        if value < profile.minimum or value > profile.maximum:
            return None
        return value


@dataclass
class _HidState:
    key: str
    logical_key: str
    group: HidGroup
    profile: BatteryProfile | None
    source_node_id: str
    name: str
    kind: DeviceKind
    connected: bool = True
    percent: int | None = None
    last_updated_utc: datetime | None = None
    next_read_at: float | None = None
    note: str = ""
    status_reason: BatteryStatusReason = BatteryStatusReason.NoProfile
    confidence: BatteryConfidence = BatteryConfidence.Low
    unavailable_logged: bool = False


class Hid24GBatteryProvider:
    """Generic HID provider driven only by external declarative profiles."""

    id = PROVIDER_ID
    transport = BatteryTransport.Dongle24G

    def __init__(
        self,
        backend: WindowsHidApi | None = None,
        group_resolver: HidGroupResolver | None = None,
        *,
        profiles_dir: Path | None = None,
        profile_store: ProfileStore | None = None,
        logger: logging.Logger | None = None,
        first_read_delay: float = FIRST_READ_DELAY_SECONDS,
        fallback_interval: float = FALLBACK_INTERVAL_SECONDS,
        timeout: float = 2.5,
    ) -> None:
        self.backend = backend or WindowsHidApi()
        self.group_resolver = group_resolver or WindowsHidGroupResolver()
        self.logger = logger or logging.getLogger("BatteryTrayHub.battery.hid24g")
        self.profile_store = profile_store or ProfileStore(
            Path(profiles_dir) if profiles_dir is not None else default_profiles_dir(),
            self.logger,
        )
        self.profile_store.load()
        self.first_read_delay = float(first_read_delay)
        self.fallback_interval = float(fallback_interval)
        self.timeout = float(timeout)
        self.reader = _ProfileHidReader()
        self._states: dict[str, _HidState] = {}

    @staticmethod
    def _group_key(vendor_id: int, product_id: int, group_id: str) -> str:
        return f"hid24g:{vendor_id:04X}:{product_id:04X}:{group_id}"

    @staticmethod
    def _serial(group: HidGroup) -> str:
        for entry in group.entries:
            serial = _valid_serial(entry.get("serial_number"))
            if serial:
                return serial
        return ""

    def _logical_key(self, group: HidGroup, role: DeviceKind) -> str:
        serial = self._serial(group)
        if serial:
            return (
                f"hid24g:sn:{group.vendor_id:04X}:{group.product_id:04X}:{serial}"
            )
        return f"hid24g:{group.vendor_id:04X}:{group.product_id:04X}:{role.value}"

    @staticmethod
    def _infer_kind(group: HidGroup) -> DeviceKind:
        usages = {(entry.get("usage_page"), entry.get("usage")) for entry in group.entries}
        if (1, 5) in usages:
            return DeviceKind.GAMEPAD
        if (1, 2) in usages and (1, 6) in usages:
            return DeviceKind.OTHER
        if (1, 2) in usages:
            return DeviceKind.MOUSE
        if (1, 6) in usages:
            return DeviceKind.KEYBOARD
        return DeviceKind.OTHER

    @staticmethod
    def _is_candidate(group: HidGroup) -> bool:
        return any(
            (
                entry.get("usage_page") == 1
                and entry.get("usage") in (2, 5, 6)
            )
            or int(entry.get("usage_page", 0)) >= 0xFF00
            for entry in group.entries
        )

    @staticmethod
    def _display_name(group: HidGroup, profile: BatteryProfile | None) -> str:
        if profile is not None:
            return profile.name
        for entry in group.entries:
            text = str(entry.get("product_string") or "").strip()
            if text:
                return text
        return f"HID 设备 {group.vendor_id:04X}:{group.product_id:04X}"

    @staticmethod
    def _source_path(group: HidGroup, profile: BatteryProfile | None) -> str:
        if profile is not None:
            target = _find_usage(group.entries, profile.usage_page, profile.usage)
            if target is not None:
                return _path_text(target.get("path", ""))
        for entry in group.entries:
            if entry.get("usage_page") == 1 and entry.get("usage") in (2, 5, 6):
                return _path_text(entry.get("path", ""))
        if group.entries:
            return _path_text(group.entries[0].get("path", ""))
        return ""

    def _discover(
        self,
    ) -> dict[str, tuple[HidGroup, BatteryProfile | None]]:
        entries = list(self.backend.enumerate_devices())
        if not entries:
            return {}
        groups_by_path = self.group_resolver.resolve(entries)
        grouped: dict[str, list[dict]] = {}
        for entry in entries:
            path = entry.get("path")
            if path is None:
                continue
            group_id = groups_by_path.get(_path_key(path))
            if not group_id:
                continue
            grouped.setdefault(group_id, []).append(entry)

        found: dict[str, tuple[HidGroup, BatteryProfile | None]] = {}
        for group_id, group_entries in grouped.items():
            first = group_entries[0]
            group = HidGroup(
                group_id=group_id,
                vendor_id=int(first.get("vendor_id", 0)),
                product_id=int(first.get("product_id", 0)),
                entries=tuple(group_entries),
            )
            profile = self.profile_store.find(
                group.vendor_id, group.product_id, group.entries
            )
            if profile is None and not self._is_candidate(group):
                continue
            key = self._group_key(group.vendor_id, group.product_id, group_id)
            found[key] = (group, profile)
        return found

    def _sample(self, state: _HidState) -> UnifiedDeviceBattery:
        has_reading = bool(
            state.connected
            and state.percent is not None
            and state.status_reason is BatteryStatusReason.Ok
        )
        return UnifiedDeviceBattery(
            device_key=state.logical_key,
            display_name=state.name,
            transport=BatteryTransport.Dongle24G,
            battery_percent=state.percent if has_reading else None,
            confidence=(
                BatteryConfidence.High if has_reading else BatteryConfidence.Low
            ),
            connection_state=(
                BatteryConnectionState.Connected
                if state.connected
                else BatteryConnectionState.Disconnected
            ),
            status_reason=(
                state.status_reason
                if state.connected
                else BatteryStatusReason.Disconnected
            ),
            last_updated_utc=state.last_updated_utc,
            source_node_id=state.source_node_id,
            device_kind=state.kind,
            charging=None,
            note=state.note,
            session_key=state.key,
        )

    def _schedule(self, state: _HidState, now: float) -> None:
        if state.profile is None:
            state.percent = None
            state.next_read_at = None
            state.status_reason = BatteryStatusReason.NoProfile
            state.confidence = BatteryConfidence.Low
            state.note = NO_PROFILE_NOTE
            state.unavailable_logged = True
        else:
            state.percent = None
            state.next_read_at = now + self.first_read_delay
            state.status_reason = BatteryStatusReason.Unsupported
            state.confidence = BatteryConfidence.Low
            state.note = WAITING_NOTE
            state.unavailable_logged = False

    def poll(self, now: float, *, force: bool = False) -> list[UnifiedDeviceBattery]:
        if force:
            self.profile_store.load()
        try:
            discovered = self._discover()
        except Exception as exc:
            self.logger.warning("battery[hid24g] discovery failed: %s", exc)
            return [
                UnifiedDeviceBattery(
                    device_key=state.key,
                    display_name=state.name,
                    transport=BatteryTransport.Dongle24G,
                    battery_percent=None,
                    confidence=BatteryConfidence.Low,
                    connection_state=BatteryConnectionState.Disconnected,
                    status_reason=BatteryStatusReason.Unsupported,
                    last_updated_utc=state.last_updated_utc,
                    source_node_id=state.source_node_id,
                    device_kind=state.kind,
                    charging=None,
                    note=f"HID 枚举失败：{exc}",
                )
                for _, state in sorted(self._states.items())
            ]

        now_utc = datetime.fromtimestamp(now, tz=timezone.utc)
        for key, (group, profile) in discovered.items():
            source = self._source_path(group, profile)
            name = self._display_name(group, profile)
            kind = profile.kind if profile is not None else self._infer_kind(group)
            role = self._infer_kind(group)
            logical_key = self._logical_key(group, role)
            previous = self._states.get(key)
            if previous is None:
                state = _HidState(
                    key=key,
                    logical_key=logical_key,
                    group=group,
                    profile=profile,
                    source_node_id=source,
                    name=name,
                    kind=kind,
                )
                self._schedule(state, now)
                self._states[key] = state
                self.logger.info(
                    "battery[hid24g] discovered key=%s source=%s profile=%s",
                    key,
                    source,
                    profile.id if profile is not None else "-",
                )
                continue

            old_profile = previous.profile.id if previous.profile is not None else None
            new_profile = profile.id if profile is not None else None
            changed = (
                old_profile != new_profile
                or previous.source_node_id != source
                or previous.group.group_id != group.group_id
            )
            was_connected = previous.connected
            previous.group = group
            previous.logical_key = logical_key
            previous.profile = profile
            previous.source_node_id = source
            previous.name = name
            previous.kind = kind
            if not was_connected:
                previous.connected = True
                self._schedule(previous, now)
            elif changed:
                self._schedule(previous, now)
                self.logger.info(
                    "battery[hid24g] profile/topology changed key=%s source=%s profile=%s",
                    key,
                    source,
                    new_profile or "-",
                )

        for key, state in self._states.items():
            if key not in discovered:
                if state.connected:
                    self.logger.info(
                        "battery[hid24g] removed key=%s last_source=%s",
                        key,
                        state.source_node_id,
                    )
                state.connected = False
                state.percent = None
                state.next_read_at = None
                state.status_reason = BatteryStatusReason.Disconnected
                state.confidence = BatteryConfidence.Low
                state.note = REMOVED_NOTE
                continue
            if not state.connected or state.profile is None:
                continue
            due = state.next_read_at is None or now >= state.next_read_at
            if not (force or due):
                continue
            before = state.percent if state.status_reason is BatteryStatusReason.Ok else None
            try:
                reading = self.reader.read(
                    state.group, state.profile, self.backend, self.timeout
                )
            except Exception as exc:
                self.logger.warning(
                    "battery[hid24g] profile read failed key=%s source=%s reason=%s",
                    key,
                    state.source_node_id,
                    exc,
                )
                reading = HidReading(
                    None,
                    None,
                    True,
                    f"{READ_FAILED_NOTE}：{exc}",
                    state.source_node_id,
                    status_reason=BatteryStatusReason.Unsupported,
                    confidence=BatteryConfidence.Low,
                )
            state.next_read_at = now + self.fallback_interval
            if reading.name:
                state.name = reading.name
            if reading.source_node_id:
                state.source_node_id = reading.source_node_id
            if reading.percent is not None:
                state.percent = reading.percent
                state.status_reason = BatteryStatusReason.Ok
                state.confidence = reading.confidence
                state.last_updated_utc = now_utc
                state.note = reading.note
                state.unavailable_logged = False
                if before != reading.percent:
                    self.logger.info(
                        "battery[hid24g] updated key=%s source=%s profile=%s percent=%s",
                        key,
                        state.source_node_id,
                        state.profile.id,
                        reading.percent,
                    )
            else:
                state.percent = None
                state.status_reason = BatteryStatusReason.Unsupported
                state.confidence = BatteryConfidence.Low
                state.note = reading.note or f"{READ_FAILED_NOTE}：Profile 未返回有效电量"
                if not state.unavailable_logged:
                    self.logger.warning(
                        "battery[hid24g] no reading key=%s source=%s profile=%s reason=%s",
                        key,
                        state.source_node_id,
                        state.profile.id,
                        state.note,
                    )
                    state.unavailable_logged = True
                if before is not None:
                    self.logger.info(
                        "battery[hid24g] cleared stale reading key=%s source=%s",
                        key,
                        state.source_node_id,
                    )

        return [self._sample(state) for _, state in sorted(self._states.items())]

    def topology_signature(self) -> tuple[object, ...]:
        try:
            return tuple(
                sorted(
                    (
                        key,
                        self._source_path(group, profile),
                        profile.id if profile is not None else "",
                    )
                    for key, (group, profile) in self._discover().items()
                )
            )
        except Exception:
            return (("error",),)

    def next_due(self, now: float) -> float | None:
        due = [
            state.next_read_at
            for state in self._states.values()
            if state.connected
            and state.profile is not None
            and state.next_read_at is not None
        ]
        return min(due) if due else None

    def close(self) -> None:
        """No persistent handles; every query closes in its own finally block."""

    def __enter__(self) -> "Hid24GBatteryProvider":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
