"""Classic Bluetooth battery through Windows' cached HFP AG property.

The PnP tree contains several nodes for one headset: the radio base node,
A2DP/AVRCP service nodes, the Hands-Free AG node and audio endpoints.  This
module indexes them by normalized Bluetooth address (with a ContainerId
fallback for nodes whose instance id has no address), chooses a primary node
for display/status, and reads the battery from the HFP AG node itself.

Only a currently connected Bluetooth audio device can produce an online
reading.  A present but stale property, a missing HFP node or a disabled HFP
feature therefore yields ``None`` (and an explicit unavailable note), never the
previous percentage.
"""

from __future__ import annotations

import ctypes
import logging
import re
from ctypes import wintypes
from dataclasses import dataclass, replace
from datetime import datetime, timezone

from ..models import DeviceKind
from .models import (
    BatteryConfidence,
    BatteryConnectionState,
    BatteryStatusReason,
    BatteryTransport,
    UnifiedDeviceBattery,
)
from .windows_pnp import (
    PnpNode,
    enumerate_present_pnp,
    parse_pnp_byte_property,
    read_devnode_property,
)

PROVIDER_ID = "bluetooth-hfp"
HFP_AG_SERVICE = "0000111E-0000-1000-8000-00805F9B34FB"
HFP_AG_SERVICE_UUID = f"{{{HFP_AG_SERVICE}}}"
AUDIO_SERVICE_TOKENS = (
    # A2DP source/sink, AVRCP, HFP/HSP, AVDTP.
    "0000110A-0000-1000-8000-00805F9B34FB",
    "0000110B-0000-1000-8000-00805F9B34FB",
    "0000110E-0000-1000-8000-00805F9B34FB",
    "00001112-0000-1000-8000-00805F9B34FB",
    "0000111E-0000-1000-8000-00805F9B34FB",
    "0000111F-0000-1000-8000-00805F9B34FB",
)
UNNAMED_DEVICE = "蓝牙音频设备"
NOT_CONNECTED_NOTE = "蓝牙未连接"
HFP_UNAVAILABLE_NOTE = "HFP 不可用 / --"
WAITING_NOTE = "已发现，等待首次读取"
READ_FAILED_NOTE = "蓝牙状态读取失败"

_BLUETOOTH_ADDRESS_PATTERNS = (
    # BTHENUM\...\B&58B0627&0&1406A75CD72B_C00000000
    re.compile(r"[&_]([0-9A-F]{12})_C[0-9A-F]{8}(?:$|[\\#])"),
    # BTHENUM\DEV_1406A75CD72B and other interface paths.
    re.compile(r"(?:DEV_|[&_\\])([0-9A-F]{12})(?:$|[\\#&_])"),
)
_ADAPTER_RE = re.compile(r"\\B&([0-9A-F]{6,8})&\d+&")
_UNNAMED_RADIO_RE = re.compile(r"^Bluetooth Device \((\d{12})\)$", re.IGNORECASE)


class _BLUETOOTH_ADDRESS(ctypes.Union):
    _fields_ = [("ullLong", ctypes.c_ulonglong), ("rgBytes", ctypes.c_ubyte * 6)]


class _SYSTEMTIME(ctypes.Structure):
    _fields_ = [
        ("wYear", wintypes.WORD),
        ("wMonth", wintypes.WORD),
        ("wDayOfWeek", wintypes.WORD),
        ("wDay", wintypes.WORD),
        ("wHour", wintypes.WORD),
        ("wMinute", wintypes.WORD),
        ("wSecond", wintypes.WORD),
        ("wMilliseconds", wintypes.WORD),
    ]


class _BLUETOOTH_DEVICE_SEARCH_PARAMS(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("fReturnAuthenticated", wintypes.BOOL),
        ("fReturnRemembered", wintypes.BOOL),
        ("fReturnUnknown", wintypes.BOOL),
        ("fReturnConnected", wintypes.BOOL),
        ("fIssueInquiry", wintypes.BOOL),
        ("cTimeoutMultiplier", ctypes.c_ubyte),
        ("hRadio", wintypes.HANDLE),
    ]


class _BLUETOOTH_DEVICE_INFO(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("Address", _BLUETOOTH_ADDRESS),
        ("ulClassofDevice", wintypes.ULONG),
        ("fConnected", wintypes.BOOL),
        ("fRemembered", wintypes.BOOL),
        ("fAuthenticated", wintypes.BOOL),
        ("stLastSeen", _SYSTEMTIME),
        ("stLastUsed", _SYSTEMTIME),
        ("szName", wintypes.WCHAR * 248),
    ]


def _bluetooth_apis():
    api = ctypes.WinDLL("bluetoothapis", use_last_error=True)
    api.BluetoothFindFirstDevice.argtypes = [
        ctypes.POINTER(_BLUETOOTH_DEVICE_SEARCH_PARAMS),
        ctypes.POINTER(_BLUETOOTH_DEVICE_INFO),
    ]
    api.BluetoothFindFirstDevice.restype = wintypes.HANDLE
    api.BluetoothFindNextDevice.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_BLUETOOTH_DEVICE_INFO),
    ]
    api.BluetoothFindNextDevice.restype = wintypes.BOOL
    api.BluetoothFindDeviceClose.argtypes = [wintypes.HANDLE]
    api.BluetoothFindDeviceClose.restype = wintypes.BOOL
    return api


@dataclass(frozen=True)
class BluetoothLink:
    """One paired Classic Bluetooth device and its live connection state."""

    address: str
    name: str
    connected: bool
    class_of_device: int = 0

    @property
    def major_device_class(self) -> int:
        return (self.class_of_device >> 8) & 0x1F


@dataclass(frozen=True)
class HfpDiscovery:
    """One normalized physical Bluetooth audio device."""

    address: str
    name: str
    connected: bool
    audio: bool
    primary_node_id: str = ""
    hfp_ag_node_ids: tuple[str, ...] = ()
    adapter_id: str = ""
    container_id: str = ""

    @property
    def device_key(self) -> str:
        return f"bluetooth:{self.address}"


@dataclass(frozen=True)
class HfpReading:
    percent: int | None
    source_node_id: str = ""
    note: str = ""


def normalize_address(value: str) -> str | None:
    text = re.sub(r"[^0-9A-F]", "", value.upper())
    return text if len(text) == 12 else None


def address_from_instance_id(instance_id: str) -> str | None:
    """Extract the remote address from a PnP instance or interface path."""
    upper = instance_id.upper()
    for pattern in _BLUETOOTH_ADDRESS_PATTERNS:
        match = pattern.search(upper)
        if match:
            return match.group(1)
    return None


def is_hfp_ag_instance(instance_id: str) -> bool:
    upper = instance_id.upper()
    return (
        HFP_AG_SERVICE_UUID in upper
        or upper.startswith("BTHHFENUM\\")
        or upper.startswith("BTHHFENUM#")
    )


def strip_hfp_suffix(name: str) -> str:
    suffix = " Hands-Free AG"
    if name.casefold().endswith(suffix.casefold()):
        return name[: -len(suffix)].strip()
    return name.strip()


def format_address(raw: bytes) -> str:
    return bytes(reversed(bytes(raw[:6]))).hex().upper()


def _link_name(raw: str, address: str) -> str:
    name = raw.strip()
    if not name or _UNNAMED_RADIO_RE.match(name):
        return ""
    return name


class WindowsBluetoothHfpReader:
    """Discover Classic audio devices and read cached HFP battery properties."""

    def __init__(self, pnp_enumerator=None) -> None:
        self._pnp_enumerator = pnp_enumerator or enumerate_present_pnp
        self._bluetooth = _bluetooth_apis()
        self._pnp_cache: tuple[PnpNode, ...] = ()

    def bluetooth_links(self) -> list[BluetoothLink]:
        """Enumerate paired Classic devices, including the live connection bit."""
        params = _BLUETOOTH_DEVICE_SEARCH_PARAMS()
        params.dwSize = ctypes.sizeof(params)
        params.fReturnAuthenticated = True
        params.fReturnRemembered = True
        params.fReturnUnknown = True
        params.fReturnConnected = True
        params.fIssueInquiry = False
        params.cTimeoutMultiplier = 1
        params.hRadio = None
        info = _BLUETOOTH_DEVICE_INFO()
        info.dwSize = ctypes.sizeof(info)
        find = self._bluetooth.BluetoothFindFirstDevice(
            ctypes.byref(params), ctypes.byref(info)
        )
        if not find:
            return []
        links: list[BluetoothLink] = []
        try:
            while True:
                address = format_address(bytes(info.Address.rgBytes))
                links.append(
                    BluetoothLink(
                        address=address,
                        name=_link_name(str(info.szName), address),
                        connected=bool(info.fConnected),
                        class_of_device=int(info.ulClassofDevice),
                    )
                )
                if not self._bluetooth.BluetoothFindNextDevice(
                    find, ctypes.byref(info)
                ):
                    break
        finally:
            self._bluetooth.BluetoothFindDeviceClose(find)
        return links

    @staticmethod
    def _container_addresses(nodes: tuple[PnpNode, ...]) -> dict[str, str]:
        by_container: dict[str, str] = {}
        for node in nodes:
            address = address_from_instance_id(node.instance_id)
            if address and node.container_id:
                by_container.setdefault(node.container_id, address)
        return by_container

    @staticmethod
    def _is_audio(link: BluetoothLink | None, nodes: list[PnpNode]) -> bool:
        if link is not None and link.class_of_device:
            major = link.major_device_class
            if major and major != 0x04:
                # Phones (major 0x02), computers, keyboards etc. are not
                # published just because a stray AG service node exists.
                return False
            if major == 0x04:
                return True
        for node in nodes:
            upper = node.instance_id.upper()
            if any(token in upper for token in AUDIO_SERVICE_TOKENS):
                return True
            if node.class_name.casefold() in {"audioendpoint", "media"}:
                return True
            if "MMDEVAPI" in upper:
                return True
        return False

    @staticmethod
    def _choose_primary(nodes: list[PnpNode], hfp_nodes: list[PnpNode]) -> PnpNode | None:
        def score(node: PnpNode) -> tuple[int, int, str]:
            upper = node.instance_id.upper()
            service = "\\{" in upper
            is_hfp = is_hfp_ag_instance(upper)
            # Prefer the radio base node, then service nodes other than HFP,
            # then the HFP AG node itself.  Names only break ties.
            rank = 2 if is_hfp else (1 if service else 0)
            return (rank, 0 if node.display_name else 1, node.instance_id)

        candidates = nodes or hfp_nodes
        if not candidates:
            return None
        return min(candidates, key=score)

    @staticmethod
    def _adapter_id(hfp_nodes: list[PnpNode]) -> str:
        for node in hfp_nodes:
            match = _ADAPTER_RE.search(node.instance_id.upper())
            if match:
                return f"B&{match.group(1)}"
        return ""

    def discover(self) -> list[HfpDiscovery]:
        """Return one discovery record per normalized Bluetooth address."""
        nodes = tuple(self._pnp_enumerator())
        links = {link.address: link for link in self.bluetooth_links()}
        container_addresses = self._container_addresses(nodes)

        grouped: dict[str, list[PnpNode]] = {}
        for node in nodes:
            upper = node.instance_id.upper()
            # Restrict the index to Bluetooth nodes and audio containers linked
            # to a Bluetooth node, rather than every unrelated PnP device.
            address = address_from_instance_id(node.instance_id)
            if address is None and node.container_id:
                address = container_addresses.get(node.container_id)
            if address is None:
                continue
            if not (
                upper.startswith("BTHENUM\\")
                or upper.startswith("BTHHFENUM\\")
                or upper.startswith("BTHLE")
                or node.container_id in container_addresses
            ):
                continue
            grouped.setdefault(address, []).append(node)

        result: list[HfpDiscovery] = []
        for address, group in grouped.items():
            link = links.get(address)
            hfp_nodes = [node for node in group if is_hfp_ag_instance(node.instance_id)]
            if not hfp_nodes and link is None:
                # Pure service/audio nodes with no radio entry cannot prove a
                # current connection; they are not new discoverable devices.
                continue
            audio = self._is_audio(link, group)
            if not audio:
                continue
            primary = self._choose_primary(group, hfp_nodes)
            hfp_ids = tuple(sorted({node.instance_id for node in hfp_nodes}))
            name = ""
            if link is not None:
                name = link.name
            if not name and primary is not None:
                name = strip_hfp_suffix(primary.display_name)
            if not name:
                for node in sorted(group, key=lambda item: item.instance_id):
                    candidate = strip_hfp_suffix(node.display_name)
                    if candidate:
                        name = candidate
                        break
            container = next((node.container_id for node in group if node.container_id), "")
            result.append(
                HfpDiscovery(
                    address=address,
                    name=name or UNNAMED_DEVICE,
                    connected=bool(link and link.connected),
                    audio=audio,
                    primary_node_id=primary.instance_id if primary else "",
                    hfp_ag_node_ids=hfp_ids,
                    adapter_id=self._adapter_id(hfp_nodes),
                    container_id=container,
                )
            )
        return sorted(result, key=lambda item: item.address)

    def signature(self) -> tuple[object, ...]:
        """Cheap topology fingerprint for the 2-second event check."""
        return tuple(
            (
                item.address,
                item.connected,
                item.hfp_ag_node_ids,
                item.primary_node_id,
            )
            for item in self.discover()
            if item.connected
        )

    def read_battery(self, discovery: HfpDiscovery) -> HfpReading:
        """Read the cached HFP battery property from the discovered AG node."""
        if not discovery.hfp_ag_node_ids:
            return HfpReading(None, note=HFP_UNAVAILABLE_NOTE)
        for instance_id in discovery.hfp_ag_node_ids:
            raw = read_devnode_property(instance_id)
            if raw is None:
                continue
            percent = parse_pnp_byte_property(raw)
            if percent is not None:
                return HfpReading(percent, instance_id, "")
        return HfpReading(None, note=HFP_UNAVAILABLE_NOTE)


@dataclass
class _HfpState:
    discovery: HfpDiscovery
    percent: int | None = None
    is_connected: bool = False
    last_updated_utc: datetime | None = None
    next_read_at: float | None = None
    note: str = ""
    source_node_id: str = ""
    unavailable_logged: bool = False


class BluetoothHfpBatteryProvider:
    """Unified channel provider for Windows' HFP Hands-Free AG cache."""

    id = PROVIDER_ID
    transport = BatteryTransport.BluetoothHfp

    def __init__(
        self,
        reader: WindowsBluetoothHfpReader | None = None,
        *,
        logger: logging.Logger | None = None,
        first_read_delay: float = 2.0,
        fallback_interval: float = 45.0,
    ) -> None:
        self.reader = reader or WindowsBluetoothHfpReader()
        self.logger = logger or logging.getLogger("BatteryTrayHub.battery.hfp")
        self.first_read_delay = float(first_read_delay)
        self.fallback_interval = float(fallback_interval)
        self._states: dict[str, _HfpState] = {}

    def set_fallback_interval(
        self, seconds: float, now: float | None = None
    ) -> None:
        self.fallback_interval = float(seconds)
        if now is None:
            return
        for state in self._states.values():
            if state.is_connected:
                state.next_read_at = now + self.fallback_interval

    def _sample(
        self,
        state: _HfpState,
        now: float,
    ) -> UnifiedDeviceBattery:
        has_reading = bool(state.is_connected and state.percent is not None)
        source = (
            state.source_node_id
            or (state.discovery.hfp_ag_node_ids[0] if state.discovery.hfp_ag_node_ids else "")
            or state.discovery.primary_node_id
        )
        return UnifiedDeviceBattery(
            device_key=state.discovery.device_key,
            display_name=state.discovery.name or UNNAMED_DEVICE,
            transport=BatteryTransport.BluetoothHfp,
            battery_percent=state.percent if has_reading else None,
            confidence=(
                BatteryConfidence.Medium if has_reading else BatteryConfidence.Low
            ),
            # Physical connection is independent of a usable HFP property.  A
            # connected headset without one is "online, percentage unknown".
            connection_state=(
                BatteryConnectionState.Connected
                if state.discovery.connected
                else BatteryConnectionState.Disconnected
            ),
            status_reason=(
                BatteryStatusReason.Ok
                if has_reading
                else (
                    BatteryStatusReason.Unsupported
                    if state.discovery.connected
                    else BatteryStatusReason.Disconnected
                )
            ),
            last_updated_utc=state.last_updated_utc,
            source_node_id=source,
            device_kind=DeviceKind.HEADSET,
            charging=None,
            note=state.note,
            primary_node_id=state.discovery.primary_node_id,
            adapter_id=state.discovery.adapter_id,
        )

    def poll(self, now: float, *, force: bool = False) -> list[UnifiedDeviceBattery]:
        try:
            discoveries = self.reader.discover()
        except Exception as exc:
            self.logger.warning("battery[hfp] discovery failed: %s", exc)
            return [
                UnifiedDeviceBattery(
                    device_key=state.discovery.device_key,
                    display_name=state.discovery.name or UNNAMED_DEVICE,
                    transport=BatteryTransport.BluetoothHfp,
                    battery_percent=None,
                    confidence=BatteryConfidence.Low,
                    connection_state=BatteryConnectionState.Disconnected,
                    status_reason=BatteryStatusReason.Unsupported,
                    last_updated_utc=state.last_updated_utc,
                    source_node_id=state.source_node_id
                    or state.discovery.primary_node_id,
                    device_kind=DeviceKind.HEADSET,
                    charging=None,
                    note=f"{READ_FAILED_NOTE}：{exc}",
                    primary_node_id=state.discovery.primary_node_id,
                    adapter_id=state.discovery.adapter_id,
                )
                for _, state in sorted(self._states.items())
            ]

        current = {item.device_key: item for item in discoveries}
        now_utc = datetime.fromtimestamp(now, tz=timezone.utc)

        for key, discovery in current.items():
            previous = self._states.get(key)
            if previous is None:
                # Paired-but-disconnected audio devices are intentionally not
                # listed until this run has seen them connected.  Devices that
                # do connect stay in ``_states`` and are marked offline below
                # after they disconnect.
                if not discovery.connected:
                    continue
                state = _HfpState(
                    discovery=discovery,
                    next_read_at=now + self.first_read_delay,
                    note=WAITING_NOTE,
                    source_node_id=(
                        discovery.hfp_ag_node_ids[0]
                        if discovery.hfp_ag_node_ids
                        else discovery.primary_node_id
                    ),
                )
                self._states[key] = state
                self.logger.info(
                    "battery[hfp] discovered key=%s primary=%s hfp=%s adapter=%s",
                    key,
                    discovery.primary_node_id,
                    ",".join(discovery.hfp_ag_node_ids) or "-",
                    discovery.adapter_id or "-",
                )
                continue

            old_connected = previous.discovery.connected
            topology_changed = (
                previous.discovery.hfp_ag_node_ids != discovery.hfp_ag_node_ids
                or previous.discovery.primary_node_id != discovery.primary_node_id
            )
            was_online = previous.is_connected
            previous.discovery = discovery
            if not discovery.connected:
                previous.percent = None
                previous.is_connected = False
                previous.next_read_at = None
                previous.note = NOT_CONNECTED_NOTE
                previous.unavailable_logged = False
                if old_connected and was_online:
                    self.logger.info(
                        "battery[hfp] disconnected key=%s last_source=%s",
                        key,
                        previous.source_node_id or "-",
                    )
            elif topology_changed:
                # The HFP node disappeared/reappeared or the primary node
                # changed: an old cached value no longer belongs to this node.
                previous.percent = None
                previous.is_connected = False
                previous.next_read_at = now + self.first_read_delay
                previous.note = WAITING_NOTE
                previous.source_node_id = (
                    discovery.hfp_ag_node_ids[0]
                    if discovery.hfp_ag_node_ids
                    else discovery.primary_node_id
                )
                previous.unavailable_logged = False
                self.logger.info(
                    "battery[hfp] topology changed key=%s primary=%s hfp=%s",
                    key,
                    discovery.primary_node_id,
                    ",".join(discovery.hfp_ag_node_ids) or "-",
                )
            elif not previous.is_connected and previous.next_read_at is None:
                previous.percent = None
                previous.next_read_at = now + self.first_read_delay
                previous.note = WAITING_NOTE
                previous.unavailable_logged = False

        for key, state in list(self._states.items()):
            discovery = current.get(key)
            if discovery is None:
                continue
            if not discovery.connected:
                continue
            due = state.next_read_at is None or now >= state.next_read_at
            if not (force or due):
                continue
            before = state.percent if state.is_connected else None
            try:
                reading = self.reader.read_battery(discovery)
            except Exception as exc:
                reading = HfpReading(None, note=f"{READ_FAILED_NOTE}：{exc}")
                self.logger.warning(
                    "battery[hfp] read failed key=%s source=%s reason=%s",
                    key,
                    state.source_node_id or discovery.primary_node_id,
                    exc,
                )
            state.next_read_at = now + self.fallback_interval
            if reading.percent is not None:
                state.percent = reading.percent
                state.is_connected = True
                state.last_updated_utc = now_utc
                state.source_node_id = reading.source_node_id
                state.note = reading.note
                state.unavailable_logged = False
                if before != reading.percent:
                    self.logger.info(
                        "battery[hfp] updated key=%s source=%s percent=%s",
                        key,
                        reading.source_node_id,
                        reading.percent,
                    )
            else:
                state.percent = None
                state.is_connected = False
                state.note = reading.note or HFP_UNAVAILABLE_NOTE
                state.source_node_id = (
                    discovery.hfp_ag_node_ids[0]
                    if discovery.hfp_ag_node_ids
                    else discovery.primary_node_id
                )
                if not state.unavailable_logged:
                    self.logger.info(
                        "battery[hfp] unavailable key=%s source=%s reason=%s",
                        key,
                        state.source_node_id
                        or discovery.primary_node_id
                        or discovery.hfp_ag_node_ids,
                        state.note,
                    )
                    state.unavailable_logged = True
                if before is not None:
                    self.logger.info(
                        "battery[hfp] cleared stale reading key=%s source=%s",
                        key,
                        state.source_node_id or "-",
                    )

        for key, state in self._states.items():
            if key not in current:
                if state.is_connected or state.percent is not None:
                    self.logger.info(
                        "battery[hfp] removed key=%s last_source=%s",
                        key,
                        state.source_node_id or "-",
                    )
                state.percent = None
                state.is_connected = False
                state.discovery = replace(state.discovery, connected=False)
                state.note = NOT_CONNECTED_NOTE
                state.next_read_at = None
                state.unavailable_logged = False

        return [
            self._sample(state, now)
            for _, state in sorted(self._states.items())
        ]

    def topology_signature(self) -> tuple[object, ...]:
        try:
            return tuple(
                (
                    item.address,
                    item.connected,
                    item.hfp_ag_node_ids,
                    item.primary_node_id,
                )
                for item in self.reader.discover()
                if item.connected
            )
        except Exception:
            return (("error",),)

    def next_due(self, now: float) -> float | None:
        due = [
            state.next_read_at
            for state in self._states.values()
            if state.discovery.connected and state.next_read_at is not None
        ]
        return min(due) if due else None

    def close(self) -> None:
        """No persistent handles; present for the provider lifecycle contract."""
