"""Bluetooth headset battery from the value Windows Settings already caches.

Classic Bluetooth headsets report battery through HFP (Hands-Free Profile).
Windows stores that value as DEVPKEY_Bluetooth_Battery on the Hands-Free Audio
Gateway node.  The provider reads that cached PnP property; it does not open a
Bluetooth socket, send HFP commands or wake the headset.

The property can outlive a connection (a previously paired device may keep its
last percentage), so only devices that Windows currently reports as connected
are published as online.  Disconnect and reconnect events change the topology
signature and make the hub refresh immediately.
"""

from __future__ import annotations

import ctypes
import re
from dataclasses import dataclass
from ctypes import wintypes

from tray_hub.models import DeviceKind, DeviceObservation

from .base import ProviderInfo

PROVIDER_ID = "headset"
HFP_AG_SERVICE = "0000111e-0000-1000-8000-00805f9b34fb"
TRANSPORT_LABEL = "蓝牙"
UNNAMED_DEVICE = "蓝牙耳机"
NOT_CONNECTED_NOTE = "蓝牙未连接"
NO_READING_NOTE = "Windows 尚未收到耳机电量"
READ_FAILED_NOTE = "蓝牙状态读取失败"

_DIGCF_PRESENT = 0x00000002
_DIGCF_ALLCLASSES = 0x00000004
_SPDRP_DEVICEDESC = 0x00000000
_SPDRP_FRIENDLYNAME = 0x0000000C
_ERROR_NOT_FOUND = 1168
_BLUETOOTH_ADDRESS_RE = re.compile(r"[&_]([0-9A-F]{12})_C[0-9A-F]{8}$")


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _DEVPROPKEY(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", wintypes.ULONG)]


class _SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("ClassGuid", _GUID),
        ("DevInst", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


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


class _BLUETOOTH_ADDRESS(ctypes.Union):
    _fields_ = [("ullLong", ctypes.c_ulonglong), ("rgBytes", ctypes.c_ubyte * 6)]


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


def _guid(text: str) -> _GUID:
    import uuid

    value = uuid.UUID(text)
    return _GUID(
        value.time_low,
        value.time_mid,
        value.time_hi_version,
        (ctypes.c_ubyte * 8)(*value.bytes[8:]),
    )


_BATTERY_PKEY = _DEVPROPKEY(
    _guid("104ea319-6ee2-4701-bd47-8ddbf425bbe5"),
    2,
)

_setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
_bluetoothapis = ctypes.WinDLL("bluetoothapis", use_last_error=True)

_setupapi.SetupDiGetClassDevsW.argtypes = [
    ctypes.POINTER(_GUID),
    wintypes.LPCWSTR,
    wintypes.HWND,
    wintypes.DWORD,
]
_setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
_setupapi.SetupDiEnumDeviceInfo.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.POINTER(_SP_DEVINFO_DATA),
]
_setupapi.SetupDiEnumDeviceInfo.restype = wintypes.BOOL
_setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_SP_DEVINFO_DATA),
    wintypes.LPWSTR,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
_setupapi.SetupDiGetDeviceInstanceIdW.restype = wintypes.BOOL
_setupapi.SetupDiGetDevicePropertyW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_SP_DEVINFO_DATA),
    ctypes.POINTER(_DEVPROPKEY),
    ctypes.POINTER(wintypes.ULONG),
    ctypes.POINTER(ctypes.c_ubyte),
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.DWORD,
]
_setupapi.SetupDiGetDevicePropertyW.restype = wintypes.BOOL
_setupapi.SetupDiGetDeviceRegistryPropertyW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_SP_DEVINFO_DATA),
    wintypes.DWORD,
    ctypes.POINTER(wintypes.ULONG),
    ctypes.POINTER(ctypes.c_ubyte),
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
_setupapi.SetupDiGetDeviceRegistryPropertyW.restype = wintypes.BOOL
_setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
_setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL

_bluetoothapis.BluetoothFindFirstDevice.argtypes = [
    ctypes.POINTER(_BLUETOOTH_DEVICE_SEARCH_PARAMS),
    ctypes.POINTER(_BLUETOOTH_DEVICE_INFO),
]
_bluetoothapis.BluetoothFindFirstDevice.restype = wintypes.HANDLE
_bluetoothapis.BluetoothFindNextDevice.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(_BLUETOOTH_DEVICE_INFO),
]
_bluetoothapis.BluetoothFindNextDevice.restype = wintypes.BOOL
_bluetoothapis.BluetoothFindDeviceClose.argtypes = [wintypes.HANDLE]
_bluetoothapis.BluetoothFindDeviceClose.restype = wintypes.BOOL


@dataclass(frozen=True)
class BluetoothDevice:
    """One paired Classic Bluetooth device known to the Windows radio."""

    address: str
    name: str
    connected: bool


@dataclass(frozen=True)
class BluetoothHeadsetSnapshot:
    """One HFP battery node, merged with its live connection state."""

    address: str
    name: str
    percent: int | None
    connected: bool


@dataclass(frozen=True)
class _BatteryNode:
    address: str
    name: str
    percent: int | None


def canonical_address(raw: bytes) -> str:
    """Convert the little-endian radio bytes to the familiar MAC display form."""
    return bytes(reversed(bytes(raw[:6]))).hex().upper()


def address_from_instance_id(instance_id: str) -> str | None:
    """Extract the remote Bluetooth address from a HFP service instance ID."""
    match = _BLUETOOTH_ADDRESS_RE.search(instance_id.upper())
    return match.group(1) if match else None


def is_hfp_ag_instance(instance_id: str) -> bool:
    return f"\\{{{HFP_AG_SERVICE.upper()}}}_" in instance_id.upper()


def parse_battery_property(raw: bytes | None) -> int | None:
    """Parse DEVPKEY_Bluetooth_Battery (byte, or DWORD on some builds)."""
    if raw is None:
        return None
    if len(raw) == 1:
        value = raw[0]
    elif len(raw) == 4:
        value = int.from_bytes(raw, "little")
    else:
        return None
    return value if 0 <= value <= 100 else None


def strip_hfp_suffix(name: str) -> str:
    suffix = " Hands-Free AG"
    if name.casefold().endswith(suffix.casefold()):
        return name[: -len(suffix)].strip()
    return name.strip()


def _registry_property(dev_info: int, data: _SP_DEVINFO_DATA, code: int) -> str:
    buf = ctypes.create_string_buffer(2048)
    required = wintypes.DWORD()
    ok = _setupapi.SetupDiGetDeviceRegistryPropertyW(
        dev_info,
        ctypes.byref(data),
        code,
        None,
        ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)),
        len(buf),
        ctypes.byref(required),
    )
    if not ok:
        return ""
    return buf.raw[: required.value].decode("utf-16-le", errors="replace").split("\x00", 1)[0]


def _battery_property(dev_info: int, data: _SP_DEVINFO_DATA) -> bytes | None:
    buf = ctypes.create_string_buffer(256)
    prop_type = wintypes.ULONG()
    required = wintypes.DWORD()
    ok = _setupapi.SetupDiGetDevicePropertyW(
        dev_info,
        ctypes.byref(data),
        ctypes.byref(_BATTERY_PKEY),
        ctypes.byref(prop_type),
        ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)),
        len(buf),
        ctypes.byref(required),
        0,
    )
    if not ok:
        if ctypes.get_last_error() == _ERROR_NOT_FOUND:
            return None
        return None
    return bytes(buf.raw[: required.value])


class WindowsBluetoothReader:
    """Read-only Windows API reader for connected Classic Bluetooth headsets."""

    def bluetooth_devices(self) -> list[BluetoothDevice]:
        """Enumerate paired Classic devices, including their live connection state."""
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
        find = _bluetoothapis.BluetoothFindFirstDevice(
            ctypes.byref(params), ctypes.byref(info)
        )
        if not find:
            return []
        devices: list[BluetoothDevice] = []
        try:
            while True:
                address = canonical_address(bytes(info.Address.rgBytes))
                name = str(info.szName).strip() or UNNAMED_DEVICE
                devices.append(BluetoothDevice(address, name, bool(info.fConnected)))
                if not _bluetoothapis.BluetoothFindNextDevice(find, ctypes.byref(info)):
                    break
        finally:
            _bluetoothapis.BluetoothFindDeviceClose(find)
        return devices

    def battery_nodes(self) -> list[_BatteryNode]:
        """Read battery properties from present Hands-Free AG PnP nodes."""
        dev_info = _setupapi.SetupDiGetClassDevsW(
            None, "BTHENUM", None, _DIGCF_PRESENT | _DIGCF_ALLCLASSES
        )
        if not dev_info or dev_info == wintypes.HANDLE(-1).value:
            return []
        found: dict[str, _BatteryNode] = {}
        try:
            index = 0
            while True:
                data = _SP_DEVINFO_DATA()
                data.cbSize = ctypes.sizeof(_SP_DEVINFO_DATA)
                if not _setupapi.SetupDiEnumDeviceInfo(
                    dev_info, index, ctypes.byref(data)
                ):
                    break
                index += 1
                instance_id = ctypes.create_unicode_buffer(1024)
                required = wintypes.DWORD()
                if not _setupapi.SetupDiGetDeviceInstanceIdW(
                    dev_info,
                    ctypes.byref(data),
                    instance_id,
                    len(instance_id),
                    ctypes.byref(required),
                ):
                    continue
                if not is_hfp_ag_instance(instance_id.value):
                    continue
                address = address_from_instance_id(instance_id.value)
                if address is None:
                    continue
                percent = parse_battery_property(_battery_property(dev_info, data))
                if percent is None:
                    continue
                name = _registry_property(dev_info, data, _SPDRP_FRIENDLYNAME)
                if not name:
                    name = _registry_property(dev_info, data, _SPDRP_DEVICEDESC)
                found[address] = _BatteryNode(address, strip_hfp_suffix(name), percent)
        finally:
            _setupapi.SetupDiDestroyDeviceInfoList(dev_info)
        return sorted(found.values(), key=lambda node: node.address)

    def snapshot(self) -> list[BluetoothHeadsetSnapshot]:
        """Merge HFP battery nodes with the live connection state."""
        devices = {device.address: device for device in self.bluetooth_devices()}
        result: list[BluetoothHeadsetSnapshot] = []
        for node in self.battery_nodes():
            device = devices.get(node.address)
            name = device.name if device and device.name else strip_hfp_suffix(node.name)
            result.append(
                BluetoothHeadsetSnapshot(
                    address=node.address,
                    name=name or UNNAMED_DEVICE,
                    percent=node.percent,
                    connected=bool(device and device.connected),
                )
            )
        return result

    def signature(self) -> tuple[object, ...]:
        """Cheap connection fingerprint; it changes on connect / disconnect."""
        return tuple(
            sorted(device.address for device in self.bluetooth_devices() if device.connected)
        )


class HeadsetProvider:
    """Publish Windows' HFP battery cache as headset observations."""

    id = PROVIDER_ID
    info = ProviderInfo(PROVIDER_ID, "蓝牙耳机（Windows HFP 电量）")
    kind = DeviceKind.HEADSET

    def __init__(self, reader: WindowsBluetoothReader | None = None) -> None:
        self.reader = reader or WindowsBluetoothReader()
        self._known: dict[str, str] = {}

    @staticmethod
    def device_id(address: str) -> str:
        return f"headset:{address.upper()}"

    def _observation(
        self,
        address: str,
        name: str,
        percent: int | None,
        present: bool,
        note: str,
    ) -> DeviceObservation:
        return DeviceObservation(
            id=self.device_id(address),
            name=name,
            kind=self.kind,
            percent=percent,
            charging=None,
            transport=TRANSPORT_LABEL,
            present=present,
            note=note,
        )

    def topology_signature(self) -> tuple[object, ...]:
        return self.reader.signature()

    def poll(self, now: float) -> list[DeviceObservation]:
        try:
            snapshots = list(self.reader.snapshot())
        except Exception as exc:
            # Keep the last reading as "sleeping" for one failed scan instead
            # of dropping a working headset to offline.
            return [
                self._observation(
                    address,
                    name,
                    None,
                    True,
                    f"{READ_FAILED_NOTE}：{exc}",
                )
                for address, name in sorted(self._known.items())
            ]

        observations: list[DeviceObservation] = []
        seen: set[str] = set()
        for snapshot in snapshots:
            address = snapshot.address.upper()
            name = snapshot.name.strip() or self._known.get(address) or UNNAMED_DEVICE
            if snapshot.connected:
                self._known[address] = name
                seen.add(address)
                if snapshot.percent is None:
                    observations.append(
                        self._observation(address, name, None, True, NO_READING_NOTE)
                    )
                else:
                    observations.append(
                        self._observation(address, name, snapshot.percent, True, "")
                    )
            elif address in self._known:
                seen.add(address)
                observations.append(
                    self._observation(
                        address, self._known[address], None, False, NOT_CONNECTED_NOTE
                    )
                )

        for address, name in sorted(self._known.items()):
            if address not in seen:
                observations.append(
                    self._observation(address, name, None, False, NOT_CONNECTED_NOTE)
                )
        return observations
