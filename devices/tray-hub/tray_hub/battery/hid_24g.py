"""Auto-discovered 2.4G receiver batteries over vendor HID protocols.

Windows exposes many HID interfaces per receiver and no standard battery
property.  The provider enumerates every HID collection, groups collections by
the physical PnP container / USB instance path, and runs the built-in protocol
handlers against that whole group.  Identical receivers on different ports are
therefore distinct, while the command and input collections of one receiver
are paired correctly.

All handles are short-lived: one query opens, reads, and closes its handles in
a ``finally`` block.  Removing a receiver only drops its state and closes any
in-flight handles; nothing is kept open between polls.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Protocol

import hid

from ..models import DeviceKind
from .flydigi import (
    FlydigiServiceBusy,
    FlydigiServiceDevice,
    FlydigiServiceError,
    FlydigiServiceReader,
    FlydigiServiceUnavailable,
)
from .models import BatteryConfidence, BatteryTransport, UnifiedDeviceBattery
from .windows_pnp import (
    PnpNode,
    enumerate_present_pnp,
    instance_id_from_hid_path,
)

PROVIDER_ID = "hid-24g"
FALLBACK_INTERVAL_SECONDS = 45.0
FIRST_READ_DELAY_SECONDS = 2.0
WAITING_NOTE = "已发现，等待首次读取"
REMOVED_NOTE = "接收器已移除"
ACCESS_DENIED_NOTE = "ERROR_ACCESS_DENIED：HID 句柄被占用，仅保留在线状态"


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


def _access_note(exc: OSError) -> str:
    if _is_access_denied(exc):
        return ACCESS_DENIED_NOTE
    return f"HID 设备访问失败：{exc}"


class HidApiBackend(Protocol):
    def enumerate_devices(self) -> list[dict]:
        ...

    def open_device(self) -> object:
        ...


class WindowsHidApi:
    """Small injectable seam around hidapi for tests and fault isolation."""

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
    present: bool
    note: str = ""
    source_node_id: str = ""
    name: str = ""
    access_denied: bool = False
    online_only: bool = False
    confidence: BatteryConfidence | None = None


class HidProtocolHandler(Protocol):
    id: str
    vendor_id: int
    product_ids: tuple[int, ...]
    kind: DeviceKind
    default_name: str

    def match(self, group: HidGroup) -> bool:
        ...

    def source_path(self, group: HidGroup) -> str:
        ...

    def read(self, group: HidGroup, backend: WindowsHidApi, timeout: float) -> HidReading:
        ...


def _find_usage(entries: tuple[dict, ...], page: int, usage: int) -> dict | None:
    for entry in entries:
        if entry.get("usage_page") == page and entry.get("usage") == usage:
            return entry
    return None


# ----- A4Tech / Bloody 1956:3031 receiver and 1956:3065 wired mouse -----
A4TECH_STATUS_QUERY = bytes([0x00, 0x80, 0xFF, 0x00, 0x00, 0x00, 0x00, 0x00, 0x80])
A4TECH_CMD_PAGE = 0xFF02
A4TECH_IN_PAGE = 0xFF01
A4TECH_USAGE = 0x0001
A4TECH_RECEIVER_PID = 0x3031
A4TECH_WIRED_PID = 0x3065
A4TECH_WIRED_NOTE = "USB 有线连接中（充电中）"
A4TECH_NO_ELECTRICITY_NOTE = "鼠标休眠或未接入接收器"


def _parse_a4tech_notification(raw: bytes) -> tuple[int | None, bool | None, str] | None:
    if len(raw) < 4 or raw[0] != 0x06:
        return None
    if raw[1] == 0x56:
        percent = raw[2] if raw[2] <= 100 else None
        return (
            percent,
            bool(raw[3]) if percent is not None else None,
            "" if percent is not None else A4TECH_NO_ELECTRICITY_NOTE,
        )
    if raw[1] == 0x58:
        return (None, False, "dock")
    if raw[1] == 0x55:
        return (None, None, "keepalive")
    return None


class A4TechMouseHandler:
    id = "a4tech-mouse"
    vendor_id = 0x1956
    product_ids = (A4TECH_RECEIVER_PID, A4TECH_WIRED_PID)
    kind = DeviceKind.MOUSE
    default_name = "双飞燕无线鼠标"

    def _channels(self, group: HidGroup) -> tuple[dict | None, dict | None]:
        return (
            _find_usage(group.entries, A4TECH_CMD_PAGE, A4TECH_USAGE),
            _find_usage(group.entries, A4TECH_IN_PAGE, A4TECH_USAGE),
        )

    def match(self, group: HidGroup) -> bool:
        if group.vendor_id != self.vendor_id or group.product_id not in self.product_ids:
            return False
        command, input_report = self._channels(group)
        if group.product_id == A4TECH_RECEIVER_PID:
            # Boot/keyboard-only collections must never match.
            return command is not None and input_report is not None
        # The wired node may lack the vendor collection; it still represents a
        # real, currently attached mouse and can be shown as charging / online.
        return True

    def source_path(self, group: HidGroup) -> str:
        command, input_report = self._channels(group)
        chosen = command or input_report
        if chosen is None and group.entries:
            chosen = group.entries[0]
        return _path_text(chosen.get("path", "")) if chosen else ""

    def read(self, group: HidGroup, backend: WindowsHidApi, timeout: float) -> HidReading:
        source = self.source_path(group)
        command, input_report = self._channels(group)
        if command is None or input_report is None:
            if group.product_id == A4TECH_WIRED_PID:
                return HidReading(
                    None, True, True, A4TECH_WIRED_NOTE, source, online_only=True
                )
            return HidReading(None, None, True, "接收器接口不完整", source)
        cmd_path = _path_key(command["path"])
        in_path = _path_key(input_report["path"])
        cmd = inp = None
        try:
            cmd = backend.open_device()
            cmd.open_path(cmd_path)
            inp = backend.open_device()
            inp.open_path(in_path)
            cmd.set_nonblocking(True)
            inp.set_nonblocking(True)
            _flush(inp, 8)
            _flush(cmd, 64)
            cmd.send_feature_report(A4TECH_STATUS_QUERY)
            fallback = HidReading(None, None, True, "等待电量上报超时", source)
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                raw = inp.read(8)
                if not raw:
                    time.sleep(0.01)
                    continue
                parsed = _parse_a4tech_notification(bytes(raw))
                if parsed is None:
                    continue
                percent, charging, note = parsed
                if percent is not None:
                    return HidReading(percent, charging, True, "", source)
                if note == "dock":
                    fallback = HidReading(
                        None, False, True, "仅收到底座状态，尚无电量数据", source
                    )
                elif note == "keepalive":
                    fallback = HidReading(None, None, True, "等待电量上报超时", source)
                elif note:
                    fallback = HidReading(None, None, True, note, source)
            return fallback
        except OSError as exc:
            return HidReading(
                None,
                True if group.product_id == A4TECH_WIRED_PID else None,
                True,
                _access_note(exc),
                source,
                access_denied=_is_access_denied(exc),
                online_only=_is_access_denied(exc),
            )
        finally:
            _close(cmd)
            _close(inp)


# ----- Compx 3554:FA09 2.4G keyboard -----
COMPX_REPORT_ID = 0x13
COMPX_REPORT_BYTES = 20
COMPX_CMD_PAGE = 0xFF02
COMPX_USAGE = 0x0002
COMPX_PID = 0xFA09
COMPX_NAME = "凌豹 2.4G 无线键盘（3554:FA09）"
COMPX_NO_DEVICE_NOTE = "键盘休眠或未响应，按任意键唤醒后会更新"
COMPX_INCOMPLETE_NOTE = "接收器接口不完整"
COMPX_DESCRIPTOR_NOTE = "接收器报告格式不匹配"
COMPX_SEND_NOTE = "电量查询发送失败"


def compx_build_query() -> bytes:
    frame = bytearray(COMPX_REPORT_BYTES)
    frame[0] = COMPX_REPORT_ID
    frame[1] = 0x4A
    frame[2] = 0x01
    frame[19] = sum(frame[:19]) & 0xFF
    return bytes(frame)


def compx_supports_by_layout(descriptor: bytes) -> bool:
    if not descriptor:
        return False
    return (
        bytes([0x85, COMPX_REPORT_ID]) in descriptor
        and bytes([0x95, 0x13]) in descriptor
        and bytes([0x81, 0x00]) in descriptor
        and bytes([0x91, 0x00]) in descriptor
    )


def _parse_compx_reply(raw: bytes) -> tuple[int | None, str] | None:
    data = bytes(raw)
    if len(data) == COMPX_REPORT_BYTES and data[0] == COMPX_REPORT_ID:
        frame = data
    elif len(data) == COMPX_REPORT_BYTES - 1:
        frame = bytes([COMPX_REPORT_ID]) + data
    else:
        return None
    if (
        frame[0] != COMPX_REPORT_ID
        or frame[1] != 0x4A
        or frame[2] != 0x01
        or frame[3] != 0x00
    ):
        return None
    if frame == compx_build_query():
        return None
    if (sum(frame[:19]) & 0xFF) != frame[19]:
        return None
    level = frame[5]
    if level == 0:
        return (None, COMPX_NO_DEVICE_NOTE)
    if not 1 <= level <= 100:
        return None
    return (level, "")


class CompxKeyboardHandler:
    id = "compx-keyboard"
    vendor_id = 0x3554
    product_ids = (COMPX_PID,)
    kind = DeviceKind.KEYBOARD
    default_name = COMPX_NAME

    def _channel(self, group: HidGroup) -> dict | None:
        return _find_usage(group.entries, COMPX_CMD_PAGE, COMPX_USAGE)

    def match(self, group: HidGroup) -> bool:
        return (
            group.vendor_id == self.vendor_id
            and group.product_id in self.product_ids
            and self._channel(group) is not None
        )

    def source_path(self, group: HidGroup) -> str:
        channel = self._channel(group)
        if channel is None and group.entries:
            channel = group.entries[0]
        return _path_text(channel.get("path", "")) if channel else ""

    def read(self, group: HidGroup, backend: WindowsHidApi, timeout: float) -> HidReading:
        source = self.source_path(group)
        channel = self._channel(group)
        if channel is None:
            return HidReading(None, None, True, COMPX_INCOMPLETE_NOTE, source)
        path = _path_key(channel["path"])
        dev = None
        try:
            dev = backend.open_device()
            dev.open_path(path)
            try:
                descriptor = bytes(dev.get_report_descriptor())  # type: ignore[attr-defined]
            except (OSError, AttributeError):
                descriptor = b""
            if not compx_supports_by_layout(descriptor):
                return HidReading(None, None, True, COMPX_DESCRIPTOR_NOTE, source)
            dev.set_nonblocking(True)  # type: ignore[attr-defined]
            _flush(dev, 64)
            query = compx_build_query()
            written = dev.write(query)  # type: ignore[attr-defined]
            if not isinstance(written, int) or written < len(query):
                return HidReading(None, None, True, COMPX_SEND_NOTE, source)
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                raw = dev.read(64)  # type: ignore[attr-defined]
                if raw:
                    parsed = _parse_compx_reply(bytes(raw))
                    if parsed is not None:
                        percent, note = parsed
                        return HidReading(
                            percent, None, True, note, source, name=COMPX_NAME
                        )
                else:
                    time.sleep(0.01)
            return HidReading(None, None, True, COMPX_NO_DEVICE_NOTE, source)
        except OSError as exc:
            return HidReading(
                None,
                None,
                True,
                _access_note(exc),
                source,
                access_denied=_is_access_denied(exc),
                online_only=_is_access_denied(exc),
            )
        finally:
            _close(dev)


class FlydigiXInputHandler:
    """Flydigi pads that clone an Xbox 360 controller in 2.4G XInput mode.

    The HID collection itself is read-only standard gamepad input.  Battery
    data is sourced from Flydigi Space Station's local service when installed;
    without that service the pad is still reported online with an unknown
    percentage instead of disappearing from the Hub.
    """

    id = "flydigi-xinput"
    vendor_id = 0x045E
    product_ids = (0x028E,)
    kind = DeviceKind.GAMEPAD
    default_name = "飞智 Xbox 模式手柄"

    def __init__(self, service_reader: FlydigiServiceReader | None = None) -> None:
        self.service_reader = service_reader or FlydigiServiceReader()

    @staticmethod
    def _product_string(group: HidGroup) -> str:
        for entry in group.entries:
            value = str(entry.get("product_string") or "").strip()
            if value:
                return value
        return ""

    @staticmethod
    def _clean_name(raw: str) -> str:
        raw = raw.strip()
        if raw.casefold().startswith("controller (") and raw.endswith(")"):
            raw = raw[len("controller (") : -1].strip()
        return raw

    @classmethod
    def _display_name(cls, group: HidGroup) -> str:
        return cls._clean_name(cls._product_string(group)) or cls.default_name

    @classmethod
    def match(cls, group: HidGroup) -> bool:
        if group.vendor_id != cls.vendor_id or group.product_id not in cls.product_ids:
            return False
        identity = " ".join(
            [cls._product_string(group).casefold(), group.group_id.casefold()]
        )
        return "flydigi" in identity or "direwolf" in identity

    def source_path(self, group: HidGroup) -> str:
        if not group.entries:
            return ""
        return _path_text(group.entries[0].get("path", ""))

    @staticmethod
    def _normalize(value: str) -> str:
        return re.sub(r"[^a-z0-9]", "", value.casefold())

    def _select_device(
        self, group: HidGroup, devices: list[FlydigiServiceDevice]
    ) -> FlydigiServiceDevice | None:
        candidates = [
            device
            for device in devices
            if device.is_connected and device.category in (0, 1)
        ]
        if not candidates:
            return None
        wanted = self._normalize(self._display_name(group))
        for device in candidates:
            advertised = self._normalize(device.product_name)
            if advertised and (
                advertised == wanted
                or advertised in wanted
                or wanted in advertised
            ):
                return device
        same_ids = [
            device
            for device in candidates
            if device.vendor_id == self.vendor_id
            and device.product_id in self.product_ids
        ]
        if len(same_ids) == 1:
            return same_ids[0]
        if len(candidates) == 1:
            return candidates[0]
        return None

    def _online_only(
        self, source: str, name: str, note: str
    ) -> HidReading:
        return HidReading(
            None,
            None,
            True,
            note,
            source,
            name=name,
            online_only=True,
            confidence=BatteryConfidence.Low,
        )

    def read(self, group: HidGroup, backend: WindowsHidApi, timeout: float) -> HidReading:
        source = self.source_path(group)
        name = self._display_name(group)
        try:
            devices = self.service_reader.connected_devices(
                timeout=max(0.5, min(float(timeout), 3.0))
            )
        except FlydigiServiceBusy as exc:
            return self._online_only(
                source,
                name,
                f"飞智手柄已连接；{exc}。请退出飞智空间站 App 后重试电量读取",
            )
        except FlydigiServiceUnavailable as exc:
            return self._online_only(
                source,
                name,
                "飞智手柄已连接；未检测到飞智空间站后台服务，电量不可用"
                "（安装并运行飞智空间站后可读取）",
            )
        except (FlydigiServiceError, OSError) as exc:
            return self._online_only(
                source, name, f"飞智手柄已连接；读取飞智空间站失败：{exc}"
            )
        device = self._select_device(group, devices)
        if device is None:
            return self._online_only(
                source,
                name,
                "飞智手柄已连接；飞智空间站未报告匹配的已连接设备，电量不可用",
            )
        percent = device.battery_percent
        if percent is None:
            return self._online_only(
                source,
                name,
                "飞智手柄已连接；飞智空间站暂未给出可用电量档位（可能休眠）",
            )
        service_name = device.product_name.strip()
        if service_name:
            name = self._clean_name(service_name) or name
        return HidReading(
            percent,
            device.charging,
            True,
            f"飞智空间站档位 {device.battery_level}（20% 步进）",
            source,
            name=name,
            confidence=BatteryConfidence.Medium,
        )


DEFAULT_HANDLERS: tuple[HidProtocolHandler, ...] = (
    A4TechMouseHandler(),
    CompxKeyboardHandler(),
    FlydigiXInputHandler(),
)


@dataclass
class _HidState:
    key: str
    group: HidGroup
    handler: HidProtocolHandler
    source_node_id: str
    name: str
    percent: int | None = None
    charging: bool | None = None
    is_connected: bool = False
    last_updated_utc: datetime | None = None
    next_read_at: float | None = None
    note: str = ""
    unavailable_logged: bool = False
    confidence: BatteryConfidence = BatteryConfidence.High


class Hid24GBatteryProvider:
    """Unified channel provider for auto-discovered 2.4G HID receivers."""

    id = PROVIDER_ID
    transport = BatteryTransport.Dongle24G

    def __init__(
        self,
        backend: WindowsHidApi | None = None,
        handlers: tuple[HidProtocolHandler, ...] | list[HidProtocolHandler] | None = None,
        group_resolver: HidGroupResolver | None = None,
        *,
        logger: logging.Logger | None = None,
        first_read_delay: float = FIRST_READ_DELAY_SECONDS,
        fallback_interval: float = FALLBACK_INTERVAL_SECONDS,
        timeout: float = 2.5,
    ) -> None:
        self.backend = backend or WindowsHidApi()
        self.handlers = tuple(handlers or DEFAULT_HANDLERS)
        self.group_resolver = group_resolver or WindowsHidGroupResolver()
        self.logger = logger or logging.getLogger("BatteryTrayHub.battery.hid24g")
        self.first_read_delay = float(first_read_delay)
        self.fallback_interval = float(fallback_interval)
        self.timeout = float(timeout)
        self._states: dict[str, _HidState] = {}

    @staticmethod
    def _group_key(vendor_id: int, product_id: int, group_id: str) -> str:
        return f"hid24g:{vendor_id:04X}:{product_id:04X}:{group_id}"

    def _discover(self) -> dict[str, tuple[HidGroup, HidProtocolHandler]]:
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

        found: dict[str, tuple[HidGroup, HidProtocolHandler]] = {}
        for group_id, group_entries in grouped.items():
            first = group_entries[0]
            group = HidGroup(
                group_id=group_id,
                vendor_id=int(first.get("vendor_id", 0)),
                product_id=int(first.get("product_id", 0)),
                entries=tuple(group_entries),
            )
            for handler in self.handlers:
                if not handler.match(group):
                    continue
                key = self._group_key(group.vendor_id, group.product_id, group_id)
                found[key] = (group, handler)
                break
        return found

    def _sample(self, state: _HidState, now: float) -> UnifiedDeviceBattery:
        has_reading = bool(state.is_connected and state.percent is not None)
        return UnifiedDeviceBattery(
            device_key=state.key,
            display_name=state.name,
            transport=BatteryTransport.Dongle24G,
            battery_percent=state.percent if state.is_connected else None,
            confidence=state.confidence if has_reading else BatteryConfidence.Low,
            is_connected=state.is_connected,
            last_updated_utc=state.last_updated_utc,
            source_node_id=state.source_node_id,
            device_kind=state.handler.kind,
            charging=state.charging,
            note=state.note,
        )

    def poll(self, now: float, *, force: bool = False) -> list[UnifiedDeviceBattery]:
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
                    is_connected=False,
                    last_updated_utc=state.last_updated_utc,
                    source_node_id=state.source_node_id,
                    device_kind=state.handler.kind,
                    charging=None,
                    note=f"2.4G 接收器枚举失败：{exc}",
                )
                for _, state in sorted(self._states.items())
            ]

        now_utc = datetime.fromtimestamp(now, tz=timezone.utc)
        for key, (group, handler) in discovered.items():
            source = handler.source_path(group)
            previous = self._states.get(key)
            if previous is None:
                self._states[key] = _HidState(
                    key=key,
                    group=group,
                    handler=handler,
                    source_node_id=source,
                    name=handler.default_name,
                    is_connected=True,
                    next_read_at=now + self.first_read_delay,
                    note=WAITING_NOTE,
                )
                self.logger.info(
                    "battery[hid24g] discovered key=%s source=%s handler=%s",
                    key,
                    source,
                    handler.id,
                )
                continue
            topology_changed = previous.source_node_id != source
            previous.group = group
            previous.handler = handler
            previous.source_node_id = source
            if topology_changed:
                previous.percent = None
                previous.charging = None
                previous.is_connected = True
                previous.next_read_at = now + self.first_read_delay
                previous.note = WAITING_NOTE
                previous.unavailable_logged = False
                self.logger.info(
                    "battery[hid24g] interface topology changed key=%s source=%s",
                    key,
                    source,
                )
            elif previous.next_read_at is None:
                # The receiver came back with the same interface path.  Give
                # vendor firmware time to finish enumeration before querying.
                previous.percent = None
                previous.charging = None
                previous.is_connected = True
                previous.next_read_at = now + self.first_read_delay
                previous.note = WAITING_NOTE
                previous.unavailable_logged = False

        for key, state in self._states.items():
            if key not in discovered:
                if state.is_connected or state.percent is not None:
                    self.logger.info(
                        "battery[hid24g] removed key=%s last_source=%s",
                        key,
                        state.source_node_id,
                    )
                state.percent = None
                state.charging = None
                state.is_connected = False
                state.next_read_at = None
                state.note = REMOVED_NOTE
                state.unavailable_logged = False
                continue
            due = state.next_read_at is None or now >= state.next_read_at
            if not (force or due):
                continue
            before = state.percent if state.is_connected else None
            try:
                reading = state.handler.read(state.group, self.backend, self.timeout)
            except Exception as exc:
                self.logger.warning(
                    "battery[hid24g] read failed key=%s source=%s reason=%s",
                    key,
                    state.source_node_id,
                    exc,
                )
                reading = HidReading(
                    None, None, True, f"HID 读取失败：{exc}", state.source_node_id
                )
            state.next_read_at = now + self.fallback_interval
            if reading.name:
                state.name = reading.name
            if reading.source_node_id:
                state.source_node_id = reading.source_node_id
            if reading.percent is not None and reading.present:
                state.percent = reading.percent
                state.charging = reading.charging
                state.is_connected = True
                state.confidence = reading.confidence or BatteryConfidence.High
                state.last_updated_utc = now_utc
                state.note = reading.note
                state.unavailable_logged = False
                if before != reading.percent:
                    self.logger.info(
                        "battery[hid24g] updated key=%s source=%s percent=%s charging=%s",
                        key,
                        state.source_node_id,
                        reading.percent,
                        reading.charging,
                    )
            else:
                state.percent = None
                state.charging = reading.charging if reading.online_only else None
                state.confidence = BatteryConfidence.Low
                # Access-denied / wired-only nodes are still physically
                # present: expose them as online with an unknown percentage.
                state.is_connected = bool(reading.online_only)
                state.note = reading.note or "本次未读到电量"
                if reading.access_denied:
                    self.logger.warning(
                        "battery[hid24g] access denied key=%s source=%s reason=%s",
                        key,
                        state.source_node_id,
                        state.note,
                    )
                    state.unavailable_logged = True
                elif not state.unavailable_logged:
                    self.logger.info(
                        "battery[hid24g] no reading key=%s source=%s reason=%s",
                        key,
                        state.source_node_id,
                        state.note,
                    )
                    state.unavailable_logged = True
                if before is not None:
                    self.logger.info(
                        "battery[hid24g] cleared stale reading key=%s source=%s",
                        key,
                        state.source_node_id,
                    )

        return [
            self._sample(state, now)
            for _, state in sorted(self._states.items())
        ]

    def topology_signature(self) -> tuple[object, ...]:
        try:
            return tuple(
                sorted(
                    (
                        key,
                        handler.source_path(group),
                        handler.id,
                    )
                    for key, (group, handler) in self._discover().items()
                )
            )
        except Exception:
            return (("error",),)

    def next_due(self, now: float) -> float | None:
        due = [
            state.next_read_at
            for state in self._states.values()
            if state.next_read_at is not None
        ]
        return min(due) if due else None

    def close(self) -> None:
        """No persistent handles; present for the provider lifecycle contract."""

    def __enter__(self) -> "Hid24GBatteryProvider":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
