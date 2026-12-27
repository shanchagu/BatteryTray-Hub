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
import re
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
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
_GENERIC_HID_NAMES = {
    "",
    "usb device",
    "usb input device",
    "usb 输入设备",
    "hid-compliant device",
    "hid-compliant vendor-defined device",
    "符合 hid 标准的供应商定义设备",
    "符合 hid 标准的用户控制设备",
    "hid-compliant system controller",
    "hid-compliant consumer control device",
}
_ROLE_KEYWORDS = {
    DeviceKind.MOUSE: ("mouse", "鼠标"),
    DeviceKind.KEYBOARD: ("keyboard", "键盘"),
    DeviceKind.GAMEPAD: (
        "gamepad",
        "game controller",
        "手柄",
        "游戏手柄",
        "xinput",
        "xbox",
    ),
    DeviceKind.HEADSET: ("headset", "headphone", "earphone", "耳机"),
}
_ROLE_DEFAULT_NAMES = {
    DeviceKind.MOUSE: "2.4G 鼠标",
    DeviceKind.KEYBOARD: "2.4G 键盘",
    DeviceKind.GAMEPAD: "2.4G 手柄",
    DeviceKind.HEADSET: "2.4G 耳机",
    DeviceKind.OTHER: "未识别 HID 设备",
}
_EPOCH = datetime.min.replace(tzinfo=timezone.utc)


class ReadResult(str, Enum):
    """Outcome of one 2.4G battery protocol attempt (also used in logs)."""

    Matched = "Matched"
    NoProfile = "NoProfile"
    AccessDenied = "AccessDenied"
    ParseError = "ParseError"


def _path_text(path: bytes | str) -> str:
    if isinstance(path, bytes):
        return path.decode("ascii", errors="ignore")
    return str(path)


def _path_key(path: bytes | str) -> bytes:
    return path if isinstance(path, bytes) else path.encode("utf-8")


def _is_bluetooth_hid_entry(entry: dict) -> bool:
    try:
        if int(entry.get("bus_type")) == 2:
            return True
    except (TypeError, ValueError):
        pass
    path = _path_text(entry.get("path", "")).upper()
    return (
        "BTHENUM" in path
        or "00001124-0000-1000-8000-00805F9B34FB" in path
    )


def _product_marks_24g(entry: dict) -> bool:
    text = str(entry.get("product_string") or "").casefold()
    if not text:
        return False
    return (
        "2.4g" in text
        or "wireless receiver" in text
        or "无线接收器" in text
    )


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


def _entry_vid_pid(
    entry: dict, fallback_vid: int | None = None, fallback_pid: int | None = None
) -> tuple[int | None, int | None]:
    try:
        vid = int(entry.get("vendor_id", entry.get("vid", fallback_vid)))
        pid = int(entry.get("product_id", entry.get("pid", fallback_pid)))
    except (TypeError, ValueError):
        return None, None
    return vid, pid


def _find_usage(
    entries: tuple[dict, ...],
    page: int,
    usage: int,
    *,
    vid: int | None = None,
    pid: int | None = None,
) -> dict | None:
    """Find a Usage across every child interface, preferring the profile IDs."""
    candidates = [
        entry
        for entry in entries
        if entry.get("usage_page") == page and entry.get("usage") == usage
    ]
    if vid is not None and pid is not None:
        for entry in candidates:
            entry_vid, entry_pid = _entry_vid_pid(entry, vid, pid)
            if entry_vid == vid and entry_pid == pid:
                return entry
    return candidates[0] if candidates else None


def _valid_serial(raw: object) -> str:
    text = " ".join(str(raw or "").strip().split())
    if not text or len(text) < 4 or len(text) > 128:
        return ""
    if text.upper() in _INVALID_SERIALS:
        return ""
    if len(set(text)) <= 2:
        return ""
    return text


def _valid_container_id(raw: object) -> str:
    """A usable DEVPKEY_Device_ContainerId (non-empty, not all zero)."""
    text = str(raw or "").strip()
    if not text:
        return ""
    compact = (
        text.strip("{}")
        .replace("-", "")
        .replace(" ", "")
        .upper()
    )
    if not compact or set(compact) == {"0"}:
        return ""
    return text


def _usb_parent_key(raw: object) -> str:
    """Normalize a USB composite instance id and strip interface suffixes."""
    text = str(raw or "").strip()
    if not text:
        return ""
    parts = text.split("\\")
    if parts and parts[0].upper() == "USB" and len(parts) >= 2:
        parts[1] = re.sub(r"&MI_[0-9A-F]{2}", "", parts[1], flags=re.IGNORECASE)
    return "\\".join(parts)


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
        records: dict[bytes, tuple[dict, PnpNode | None]] = {}
        for entry in entries:
            path = entry.get("path")
            if path is None:
                continue
            key = _path_key(path)
            instance_id = instance_id_from_hid_path(path).upper()
            node = by_instance.get(instance_id)
            records[key] = (entry, node)
            if node is not None:
                container_id = _valid_container_id(node.container_id)
                entry["pnp_friendly_name"] = node.display_name
                entry["pnp_description"] = node.description
                entry["pnp_class"] = node.class_name
                entry["container_id"] = container_id
                entry["usb_instance_id"] = _usb_parent_key(node.usb_instance_id)

        # Merge by EITHER the physical ContainerId OR a shared composite USB
        # parent.  Union-find also handles the transitive case where some
        # interfaces lack a ContainerId.
        parent = {key: key for key in records}

        def find(key: bytes) -> bytes:
            while parent[key] != key:
                parent[key] = parent[parent[key]]
                key = parent[key]
            return key

        def union(left: bytes, right: bytes) -> None:
            left_root, right_root = find(left), find(right)
            if left_root != right_root:
                parent[right_root] = left_root

        owners: dict[tuple[str, str], bytes] = {}
        for key, (_, node) in records.items():
            if node is None:
                continue
            for attribute, value in (
                ("container", _valid_container_id(node.container_id)),
                ("usb", _usb_parent_key(node.usb_instance_id)),
            ):
                if not value:
                    continue
                marker = (attribute, value)
                if marker in owners:
                    union(owners[marker], key)
                else:
                    owners[marker] = key

        members: dict[bytes, list[tuple[bytes, PnpNode | None]]] = {}
        for key, (_, node) in records.items():
            members.setdefault(find(key), []).append((key, node))

        group_by_root: dict[bytes, str] = {}
        for root, values in members.items():
            containers = sorted(
                {
                    _valid_container_id(node.container_id)
                    for _, node in values
                    if node and _valid_container_id(node.container_id)
                }
            )
            usbs = sorted(
                {
                    _usb_parent_key(node.usb_instance_id)
                    for _, node in values
                    if node and _usb_parent_key(node.usb_instance_id)
                }
            )
            if containers:
                group_by_root[root] = f"container:{containers[0]}"
            elif usbs:
                group_by_root[root] = f"usb:{usbs[0]}"
            else:
                group_by_root[root] = "path:" + _path_text(min(key for key, _ in values))

        result: dict[bytes, str] = {}
        for key in records:
            result[key] = group_by_root[find(key)]
        return result


@dataclass(frozen=True)
class HidGroup:
    group_id: str
    vendor_id: int
    product_id: int
    entries: tuple[dict, ...]

    # The aggregated parent keeps every child HID interface.  These read-only
    # views make that contract explicit for diagnostics and for profile
    # matching; they are never narrowed to a single interface.
    @property
    def child_device_paths(self) -> tuple[str, ...]:
        paths: list[str] = []
        for entry in self.entries:
            path = _path_text(entry.get("path", ""))
            if path and path not in paths:
                paths.append(path)
        return tuple(paths)

    @property
    def usage_pages(self) -> tuple[int, ...]:
        pages: set[int] = set()
        for entry in self.entries:
            try:
                pages.add(int(entry.get("usage_page", 0)))
            except (TypeError, ValueError):
                continue
        return tuple(sorted(pages))

    @property
    def usage_pairs(self) -> tuple[tuple[int, int], ...]:
        pairs: set[tuple[int, int]] = set()
        for entry in self.entries:
            try:
                pairs.add(
                    (
                        int(entry.get("usage_page", 0)),
                        int(entry.get("usage", 0)),
                    )
                )
            except (TypeError, ValueError):
                continue
        return tuple(sorted(pairs))

    # PascalCase aliases are part of the reported parent-child contract.
    @property
    def ChildDevicePaths(self) -> tuple[str, ...]:  # noqa: N802
        return self.child_device_paths

    @property
    def UsagePages(self) -> tuple[int, ...]:  # noqa: N802
        return self.usage_pages

    @property
    def UsagePage(self) -> tuple[int, ...]:  # noqa: N802
        return self.usage_pages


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
    result: ReadResult = ReadResult.Matched


class _ProfileHidReader:
    """Execute one profile's read-only query/report contract."""

    def read(
        self,
        group: HidGroup,
        profile: BatteryProfile,
        backend: WindowsHidApi,
        timeout: float,
    ) -> HidReading:
        target = _find_usage(
            group.entries,
            profile.usage_page,
            profile.usage,
            vid=profile.vid,
            pid=profile.pid,
        )
        if target is None:
            return self._unsupported(
                "", "Profile 指定的目标 Usage 不存在于当前 HID 设备"
            )
        source = _path_text(target.get("path", ""))
        target_path = _path_key(target["path"])
        query = profile.query
        query_info = None
        if query is not None:
            query_info = _find_usage(
                group.entries,
                query.usage_page,
                query.usage,
                vid=profile.vid,
                pid=profile.pid,
            )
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
                return self._unsupported(
                    source,
                    ACCESS_DENIED_NOTE,
                    exc,
                    result=ReadResult.AccessDenied,
                )
            return self._unsupported(source, f"设备访问失败：{exc}", exc)
        finally:
            if query_dev is not None and query_dev is not target_dev:
                _close(query_dev)
            _close(target_dev)

    @staticmethod
    def _unsupported(
        source: str,
        reason: str,
        exc: OSError | None = None,
        *,
        result: ReadResult = ReadResult.ParseError,
    ) -> HidReading:
        return HidReading(
            None,
            None,
            True,
            f"{READ_FAILED_NOTE}：{reason}",
            source,
            status_reason=BatteryStatusReason.Unsupported,
            confidence=BatteryConfidence.Low,
            result=result,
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
    transport: BatteryTransport = BatteryTransport.Dongle24G
    role: DeviceKind = DeviceKind.OTHER
    recognized: bool = True
    connected: bool = True
    percent: int | None = None
    last_updated_utc: datetime | None = None
    next_read_at: float | None = None
    note: str = ""
    status_reason: BatteryStatusReason = BatteryStatusReason.NoProfile
    confidence: BatteryConfidence = BatteryConfidence.Low
    unavailable_logged: bool = False
    read_result: ReadResult = ReadResult.NoProfile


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

    def set_fallback_interval(
        self, seconds: float, now: float | None = None
    ) -> None:
        self.fallback_interval = float(seconds)
        if now is None:
            return
        for state in self._states.values():
            if state.connected and state.profile is not None:
                state.next_read_at = now + self.fallback_interval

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

    @staticmethod
    def _group_transport(
        group: HidGroup, profile: BatteryProfile | None
    ) -> BatteryTransport:
        # 1. Bluetooth HID is the only reliably distinguishable bus type.
        for entry in group.entries:
            if _is_bluetooth_hid_entry(entry):
                return BatteryTransport.BluetoothHid
        # 2. An explicit local profile declaration wins over product-name
        #    guesses (a 2.4G receiver may identify itself as "Wired ...").
        if profile is not None:
            if profile.transport == "2.4g":
                return BatteryTransport.Dongle24G
            if profile.transport == "wired":
                return BatteryTransport.UsbWired
            if profile.transport == "bluetooth":
                return BatteryTransport.BluetoothHid
        # 3. Common 2.4G receiver product names.
        for entry in group.entries:
            if _product_marks_24g(entry):
                return BatteryTransport.Dongle24G
        # 4. USB HID without stronger evidence: report as wired.  The menu can
        #    optionally show the more honest unknown label.
        return BatteryTransport.UsbWired

    def _logical_key(self, group: HidGroup, role: DeviceKind) -> str:
        serial = self._serial(group)
        if serial:
            return (
                f"hid24g:sn:{group.vendor_id:04X}:{group.product_id:04X}:{serial}"
            )
        return f"hid24g:{group.vendor_id:04X}:{group.product_id:04X}:{role.value}"

    @staticmethod
    def _role_from_text(text: str) -> DeviceKind | None:
        lowered = text.casefold()
        found = [
            role
            for role, keywords in _ROLE_KEYWORDS.items()
            if any(keyword in lowered for keyword in keywords)
        ]
        return found[0] if len(found) == 1 else None

    @staticmethod
    def _meaningful(text: object) -> str:
        value = str(text or "").strip()
        return "" if value.casefold() in _GENERIC_HID_NAMES else value

    @staticmethod
    def _entry_usage_role(entry: dict) -> DeviceKind | None:
        try:
            page = int(entry.get("usage_page", 0))
            usage = int(entry.get("usage", 0))
        except (TypeError, ValueError):
            return None
        if page == 1:
            if usage == 2:
                return DeviceKind.MOUSE
            if usage == 6:
                return DeviceKind.KEYBOARD
            if usage == 5:
                return DeviceKind.GAMEPAD
        if page == 0x0B:
            return DeviceKind.HEADSET
        return None

    @classmethod
    def _entry_roles(cls, entry: dict) -> set[DeviceKind]:
        roles: set[DeviceKind] = set()
        usage_role = cls._entry_usage_role(entry)
        if usage_role is not None:
            roles.add(usage_role)
        # PnP friendly names and product strings also carry role evidence.
        # This keeps a keyboard discoverable when its boot-usage collection is
        # temporarily absent because another process holds the HID handle.
        for field in ("product_string", "pnp_friendly_name"):
            text = cls._meaningful(entry.get(field))
            if not text:
                continue
            role = cls._role_from_text(text)
            if role is not None:
                roles.add(role)
        return roles

    @classmethod
    def _entry_role(cls, entry: dict) -> DeviceKind:
        usage_role = cls._entry_usage_role(entry)
        if usage_role is not None:
            return usage_role
        roles = cls._entry_roles(entry)
        for role in (
            DeviceKind.KEYBOARD,
            DeviceKind.MOUSE,
            DeviceKind.GAMEPAD,
            DeviceKind.HEADSET,
        ):
            if role in roles:
                return role
        return DeviceKind.OTHER

    @staticmethod
    def _has_consumer_control(entries: tuple[dict, ...]) -> bool:
        for entry in entries:
            try:
                if (
                    int(entry.get("usage_page", 0)) == 0x0C
                    and int(entry.get("usage", 0)) == 1
                ):
                    return True
            except (TypeError, ValueError):
                continue
        return False

    @classmethod
    def _consumer_keyboard_fallback(cls, entries: tuple[dict, ...]) -> bool:
        """Whether Consumer Control plus no other role should count as keyboard.

        Keyboards often expose their media keys on a Consumer Control
        collection even when the boot-keyboard collection is not enumerated.
        Microphones/headsets also expose Consumer Control, so their names are
        explicitly excluded from this fallback.
        """
        if not cls._has_consumer_control(entries):
            return False
        text = " ".join(
            str(entry.get(field) or "")
            for entry in entries
            for field in ("product_string", "pnp_friendly_name")
        ).casefold()
        tokens = {token for token in re.split(r"[^0-9a-z]+", text) if token}
        if (
            "mic" in tokens
            or any(token.endswith("mic") for token in tokens)
            or any(
                keyword in text
                for keyword in (
                    "microphone",
                    "麦克风",
                    "麦克",
                    "headset",
                    "headphone",
                    "earphone",
                    "耳机",
                    "gamepad",
                    "手柄",
                )
            )
        ):
            return False
        return True

    @classmethod
    def _roles_of_entries(cls, entries: tuple[dict, ...]) -> set[DeviceKind]:
        roles: set[DeviceKind] = set()
        for entry in entries:
            roles.update(cls._entry_roles(entry))
        if not roles and cls._consumer_keyboard_fallback(entries):
            roles.add(DeviceKind.KEYBOARD)
        return roles

    @classmethod
    def _infer_kind(cls, group: HidGroup) -> DeviceKind:
        roles: set[DeviceKind] = set()
        for entry in group.entries:
            usage_role = cls._entry_usage_role(entry)
            if usage_role is not None:
                roles.add(usage_role)
        if len(roles) == 1:
            return next(iter(roles))
        product_roles = {
            role
            for role in (
                cls._role_from_text(cls._meaningful(entry.get("product_string")))
                for entry in group.entries
            )
            if role is not None
        }
        if len(product_roles) == 1:
            return next(iter(product_roles))
        friendly_roles = {
            role
            for role in (
                cls._role_from_text(
                    cls._meaningful(entry.get("pnp_friendly_name"))
                )
                for entry in group.entries
            )
            if role is not None
        }
        if len(friendly_roles) == 1:
            return next(iter(friendly_roles))
        if roles == {DeviceKind.KEYBOARD, DeviceKind.MOUSE}:
            return DeviceKind.KEYBOARD
        if not roles and cls._consumer_keyboard_fallback(group.entries):
            return DeviceKind.KEYBOARD
        return DeviceKind.OTHER

    @classmethod
    def _display_name(
        cls, group: HidGroup, profile: BatteryProfile | None, role: DeviceKind
    ) -> str:
        if profile is not None:
            return profile.name
        for entry in group.entries:
            text = cls._meaningful(entry.get("product_string"))
            product_role = cls._role_from_text(text) if text else None
            if text and (
                role is DeviceKind.OTHER
                or product_role in (None, role)
            ):
                return text
        for entry in group.entries:
            text = cls._meaningful(entry.get("pnp_friendly_name"))
            friendly_role = cls._role_from_text(text) if text else None
            if text and (
                role is DeviceKind.OTHER
                or friendly_role in (None, role)
            ):
                return text
        # Keep a meaningful name even when it only carries the other role of
        # a combo receiver; the role label above still identifies the card.
        for entry in group.entries:
            text = cls._meaningful(entry.get("product_string"))
            if text:
                return text
        for entry in group.entries:
            text = cls._meaningful(entry.get("pnp_friendly_name"))
            if text:
                return text
        return (
            _ROLE_DEFAULT_NAMES.get(role)
            or f"HID 设备 {group.vendor_id:04X}:{group.product_id:04X}"
        )

    @staticmethod
    def _source_path(group: HidGroup, profile: BatteryProfile | None) -> str:
        if profile is not None:
            target = _find_usage(
                group.entries,
                profile.usage_page,
                profile.usage,
                vid=profile.vid,
                pid=profile.pid,
            )
            if target is not None:
                return _path_text(target.get("path", ""))
        for entry in group.entries:
            if entry.get("usage_page") == 1 and entry.get("usage") in (2, 5, 6):
                return _path_text(entry.get("path", ""))
        if group.entries:
            return _path_text(group.entries[0].get("path", ""))
        return ""

    def _log_discover_drop(
        self,
        reason: str,
        container_id: str,
        entry: dict,
        role: DeviceKind,
    ) -> None:
        try:
            vendor_id = int(entry.get("vendor_id", 0))
            product_id = int(entry.get("product_id", 0))
        except (TypeError, ValueError):
            vendor_id, product_id = 0, 0
        try:
            usage_page = int(entry.get("usage_page", 0))
            usage = int(entry.get("usage", 0))
        except (TypeError, ValueError):
            usage_page, usage = 0, 0
        self.logger.warning(
            "[Discover-Drop] Reason=%s ContainerId=%s VidPid=%04X:%04X "
            "UsagePage=0x%04X Usage=0x%04X Role=%s",
            reason,
            container_id or "-",
            vendor_id,
            product_id,
            usage_page,
            usage,
            role.value,
        )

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
            container_id = _valid_container_id(entry.get("container_id"))
            usb_parent = _usb_parent_key(entry.get("usb_instance_id"))
            role_hint = self._entry_role(entry)
            if path is None:
                self._log_discover_drop(
                    "missing-device-path", container_id, entry, role_hint
                )
                continue
            group_id = groups_by_path.get(_path_key(path))
            if not group_id:
                # A transient PnP lookup failure (for example while another
                # process holds the HID handle) must not hide the collection.
                # Keep it under a physical fallback group and let role
                # recognition below decide whether it is a real peripheral.
                group_id = (
                    f"container:{container_id}"
                    if container_id
                    else (
                        f"usb:{usb_parent}"
                        if usb_parent
                        else "path:" + _path_text(path)
                    )
                )
                self.logger.warning(
                    "battery[hid24g] resolver missed HID interface; "
                    "using fallback group=%s path=%s",
                    group_id,
                    _path_text(path),
                )
            grouped.setdefault(group_id, []).append(entry)

        found: dict[str, tuple[HidGroup, BatteryProfile | None]] = {}
        for group_id, group_entries in grouped.items():
            # Enumerate order is not stable.  Keep every child interface but
            # pick the primary identity deterministically.
            group_entries.sort(
                key=lambda entry: (
                    _path_text(entry.get("path", "")),
                    str(entry.get("usage_page", "")),
                    str(entry.get("usage", "")),
                )
            )
            first = group_entries[0]
            group = HidGroup(
                group_id=group_id,
                vendor_id=int(first.get("vendor_id", 0)),
                product_id=int(first.get("product_id", 0)),
                entries=tuple(group_entries),
            )
            kind = self._infer_kind(group)
            # A physical receiver is exactly one record.  The kind decides
            # which role-specific profile may attach; a wrong-kind profile
            # (for example a mouse rule on a keyboard receiver) must not
            # swallow the device or replace its role.  Unknown-kind groups
            # keep the permissive legacy lookup.
            profile = self.profile_store.find(
                group.vendor_id,
                group.product_id,
                group.entries,
                role=kind,
            )
            if profile is not None:
                owner = next(
                    (
                        entry
                        for entry in group.entries
                        if profile.matches_interface(
                            entry,
                            group.vendor_id,
                            group.product_id,
                        )
                    ),
                    None,
                )
                if owner is not None:
                    vendor_id, product_id = _entry_vid_pid(
                        owner, group.vendor_id, group.product_id
                    )
                    if vendor_id is not None and product_id is not None:
                        group = replace(
                            group,
                            vendor_id=vendor_id,
                            product_id=product_id,
                        )
            key = self._group_key(
                group.vendor_id,
                group.product_id,
                group_id,
            )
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
            transport=state.transport,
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
            recognized=state.recognized,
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

    def _log_read_result(
        self,
        state: _HidState,
        profile: BatteryProfile | None,
        result: ReadResult,
    ) -> None:
        """Emit the stable one-line diagnostic used to distinguish failures."""
        self.logger.info(
            "[24G-Battery] LogicalKey=%s MatchedProfile=%s ChildCount=%d "
            "ReadResult=%s",
            state.logical_key,
            profile.id if profile is not None else "-",
            len(state.group.entries),
            result.value,
        )

    def try_read_battery(
        self,
        state: _HidState,
        now: float,
        now_utc: datetime | None = None,
    ) -> ReadResult:
        """Attempt one battery read and classify the outcome.

        This is the only place that turns a profile into a percentage.  It is
        called for scheduled reads and again after a LogicalKey/session
        migration, so an old "no battery protocol" result is never reused.
        """
        now_utc = now_utc or datetime.fromtimestamp(now, tz=timezone.utc)
        profile = state.profile
        if not state.connected or profile is None:
            state.percent = None
            state.next_read_at = None
            state.status_reason = BatteryStatusReason.NoProfile
            state.confidence = BatteryConfidence.Low
            state.note = NO_PROFILE_NOTE
            state.unavailable_logged = True
            state.read_result = ReadResult.NoProfile
            self._log_read_result(state, profile, ReadResult.NoProfile)
            return ReadResult.NoProfile

        before = (
            state.percent
            if state.status_reason is BatteryStatusReason.Ok
            else None
        )
        try:
            reading = self.reader.read(
                state.group, profile, self.backend, self.timeout
            )
        except Exception as exc:
            self.logger.warning(
                "battery[hid24g] profile read failed key=%s source=%s reason=%s",
                state.key,
                state.source_node_id,
                exc,
            )
            denied = isinstance(exc, OSError) and _is_access_denied(exc)
            result = (
                ReadResult.AccessDenied if denied else ReadResult.ParseError
            )
            reading = HidReading(
                None,
                None,
                True,
                f"{READ_FAILED_NOTE}：{exc}",
                state.source_node_id,
                status_reason=BatteryStatusReason.Unsupported,
                confidence=BatteryConfidence.Low,
                result=result,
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
            state.read_result = ReadResult.Matched
            self._log_read_result(state, profile, ReadResult.Matched)
            if before != reading.percent:
                self.logger.info(
                    "battery[hid24g] updated key=%s source=%s profile=%s percent=%s",
                    state.key,
                    state.source_node_id,
                    profile.id,
                    reading.percent,
                )
            return ReadResult.Matched

        result = reading.result
        if result is ReadResult.Matched:
            result = ReadResult.ParseError
        state.percent = None
        state.status_reason = BatteryStatusReason.Unsupported
        state.confidence = BatteryConfidence.Low
        state.note = reading.note or f"{READ_FAILED_NOTE}：Profile 未返回有效电量"
        state.read_result = result
        if not state.unavailable_logged:
            self.logger.warning(
                "battery[hid24g] no reading key=%s source=%s profile=%s reason=%s",
                state.key,
                state.source_node_id,
                profile.id,
                state.note,
            )
            state.unavailable_logged = True
        if before is not None:
            self.logger.info(
                "battery[hid24g] cleared stale reading key=%s source=%s",
                state.key,
                state.source_node_id,
            )
        self._log_read_result(state, profile, result)
        return result

    def TryReadBattery(
        self,
        state: _HidState,
        now: float,
        now_utc: datetime | None = None,
    ) -> ReadResult:
        """Compatibility alias for the documented TryReadBattery contract."""
        return self.try_read_battery(state, now, now_utc)

    def poll(self, now: float, *, force: bool = False) -> list[UnifiedDeviceBattery]:
        if force:
            self.profile_store.load()
        try:
            discovered = self._discover()
        except Exception as exc:
            self.logger.warning("battery[hid24g] discovery failed: %s", exc)
            return [
                UnifiedDeviceBattery(
                    device_key=state.logical_key,
                    display_name=state.name,
                    transport=state.transport,
                    battery_percent=None,
                    confidence=BatteryConfidence.Low,
                    connection_state=BatteryConnectionState.Disconnected,
                    status_reason=BatteryStatusReason.Unsupported,
                    last_updated_utc=state.last_updated_utc,
                    source_node_id=state.source_node_id,
                    device_kind=state.kind,
                    charging=None,
                    note=f"HID 枚举失败：{exc}",
                    session_key=state.key,
                    recognized=state.recognized,
                )
                for _, state in sorted(self._states.items())
            ]

        now_utc = datetime.fromtimestamp(now, tz=timezone.utc)
        claimed: set[str] = set()
        for key in sorted(discovered):
            group, profile = discovered[key]
            source = self._source_path(group, profile)
            role = self._infer_kind(group)
            name = self._display_name(group, profile, role)
            kind = profile.kind if profile is not None else role
            recognized = profile is not None or role is not DeviceKind.OTHER
            transport = self._group_transport(group, profile)
            logical_key = self._logical_key(group, role)
            previous = self._states.get(key)
            migrated_session = False
            if previous is None:
                # A new USB session (for example after the receiver moved to
                # another port) carries no state of its own.  Reuse the newest
                # historical state with the same LogicalKey so its history is
                # preserved and the read can be retried immediately, never
                # leaving the migrated row stuck on "no battery protocol".
                historical = [
                    state
                    for state_key, state in self._states.items()
                    if state_key not in discovered
                    and state_key not in claimed
                    and state.logical_key == logical_key
                ]
                if historical:
                    previous = max(
                        historical,
                        key=lambda state: (
                            state.last_updated_utc or _EPOCH,
                            state.key,
                        ),
                    )
                    claimed.add(previous.key)
                    del self._states[previous.key]
                    previous.key = key
                    migrated_session = True

            if previous is None:
                state = _HidState(
                    key=key,
                    logical_key=logical_key,
                    group=group,
                    profile=profile,
                    source_node_id=source,
                    name=name,
                    kind=kind,
                    role=role,
                    transport=transport,
                    recognized=recognized,
                )
                self._schedule(state, now)
                if profile is None:
                    # No I/O: record the structured NoProfile reason once.
                    self.try_read_battery(state, now, now_utc)
                self._states[key] = state
                self.logger.info(
                    "battery[hid24g] discovered key=%s source=%s profile=%s "
                    "name=%s recognized=%s",
                    key,
                    source,
                    profile.id if profile is not None else "-",
                    name,
                    recognized,
                )
                continue

            old_profile_object = previous.profile
            old_profile = (
                old_profile_object.id
                if old_profile_object is not None
                else None
            )
            old_logical_key = previous.logical_key
            new_profile = profile.id if profile is not None else None
            old_connected = previous.connected
            old_source = previous.source_node_id
            old_group_id = previous.group.group_id
            old_transport = previous.transport
            changed = (
                old_profile != new_profile
                or old_source != source
                or old_group_id != group.group_id
                or old_transport != transport
                or migrated_session
            )
            logical_migrated = old_logical_key != logical_key
            profile_appeared = (
                old_profile_object is None and profile is not None
            )
            profile_disappeared = (
                old_profile_object is not None and profile is None
            )

            previous.group = group
            previous.logical_key = logical_key
            previous.profile = profile
            previous.source_node_id = source
            previous.name = name
            previous.kind = kind
            previous.role = role
            previous.transport = transport
            previous.recognized = recognized
            self._states[key] = previous

            # The old "no protocol" cache is explicitly invalidated by any
            # identity/profile migration.  When a profile is available the
            # retry is due immediately; a profile-less device is reclassified
            # and logged as NoProfile.
            retry_now = bool(
                profile is not None
                and (
                    migrated_session
                    or logical_migrated
                    or profile_appeared
                )
            )
            if not old_connected:
                previous.connected = True
                self._schedule(previous, now)
                if profile is None and (
                    migrated_session or logical_migrated or profile_disappeared
                ):
                    self.try_read_battery(previous, now, now_utc)
                elif retry_now:
                    previous.next_read_at = now
            elif changed or logical_migrated:
                self._schedule(previous, now)
                if profile is None and (
                    profile_disappeared or migrated_session or logical_migrated
                ):
                    self.try_read_battery(previous, now, now_utc)
                elif retry_now:
                    previous.next_read_at = now
                self.logger.info(
                    "battery[hid24g] profile/topology changed key=%s "
                    "source=%s profile=%s logical_migrated=%s "
                    "session_migrated=%s",
                    key,
                    source,
                    new_profile or "-",
                    logical_migrated,
                    migrated_session,
                )
            elif retry_now:
                # A migrated state may have been considered "connected" by the
                # previous poll while its key changed underneath it.
                previous.connected = True
                self._schedule(previous, now)
                previous.next_read_at = now

            if migrated_session or logical_migrated:
                self.logger.info(
                    "battery[hid24g] identity migrated key=%s "
                    "old_logical=%s new_logical=%s session_migrated=%s",
                    key,
                    old_logical_key,
                    logical_key,
                    migrated_session,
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
            self.try_read_battery(state, now, now_utc)

        return [self._sample(state) for _, state in sorted(self._states.items())]

    def topology_signature(self) -> tuple[object, ...]:
        try:
            return tuple(
                sorted(
                    (
                        key,
                        self._source_path(group, profile),
                        profile.id if profile is not None else "",
                        group.child_device_paths,
                        group.usage_pairs,
                        self._group_transport(group, profile).value,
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
