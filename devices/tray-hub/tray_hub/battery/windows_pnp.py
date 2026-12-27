"""Read-only Windows PnP topology helpers shared by the battery channels.

A device interface path (HID) or a service instance id (Bluetooth) is only one
node in a larger PnP tree.  This module resolves the physical container and
the USB instance path so callers can group interfaces of one receiver without
ever guessing from a display name.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from dataclasses import dataclass

_CM_LOCATE_DEVNODE_NORMAL = 0
_CR_SUCCESS = 0
_DIGCF_PRESENT = 0x00000002
_DIGCF_ALLCLASSES = 0x00000004
_SPDRP_DEVICEDESC = 0x00000000
_SPDRP_FRIENDLYNAME = 0x0000000C
_SPDRP_CLASS = 0x00000007

class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class DEVPROPKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.ULONG)]


class SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("ClassGuid", GUID),
        ("DevInst", wintypes.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


def guid(text: str) -> GUID:
    import uuid

    value = uuid.UUID(text)
    return GUID(
        value.time_low,
        value.time_mid,
        value.time_hi_version,
        (ctypes.c_ubyte * 8)(*value.bytes[8:]),
    )


def devpropkey(guid_text: str, pid: int) -> DEVPROPKEY:
    return DEVPROPKEY(guid(guid_text), pid)


DEVPKEY_DEVICE_CONTAINERID = devpropkey("8c7ed206-3f8a-4827-b3ab-ae9e1faefc6c", 2)
DEVPKEY_BLUETOOTH_BATTERY = devpropkey("104ea319-6ee2-4701-bd47-8ddbf425bbe5", 2)


@dataclass(frozen=True)
class PnpNode:
    """One present PnP node with the topology needed for identity matching."""

    instance_id: str
    class_name: str = ""
    friendly_name: str = ""
    description: str = ""
    container_id: str = ""
    parent_chain: tuple[str, ...] = ()

    @property
    def display_name(self) -> str:
        return self.friendly_name or self.description or self.class_name

    @property
    def usb_instance_id(self) -> str | None:
        """The composite USB device instance (not an interface child)."""
        usb = [
            parent
            for parent in self.parent_chain
            if parent.upper().startswith("USB\\")
            and not parent.upper().startswith("USB\\ROOT_HUB")
        ]
        # CM_Get_Parent walks from the HID interface upward.  The last USB
        # node before ROOT_HUB is the composite receiver, which stays the same
        # for every interface collection it exposes.
        return usb[-1] if usb else None


class _SetupApi:
    def __init__(self) -> None:
        self.setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
        self.cfg = ctypes.WinDLL("cfgmgr32", use_last_error=True)
        self.setupapi.SetupDiGetClassDevsW.argtypes = [
            ctypes.POINTER(GUID),
            wintypes.LPCWSTR,
            wintypes.HWND,
            wintypes.DWORD,
        ]
        self.setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
        self.setupapi.SetupDiEnumDeviceInfo.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(SP_DEVINFO_DATA),
        ]
        self.setupapi.SetupDiEnumDeviceInfo.restype = wintypes.BOOL
        self.setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(SP_DEVINFO_DATA),
            wintypes.LPWSTR,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        self.setupapi.SetupDiGetDeviceInstanceIdW.restype = wintypes.BOOL
        self.setupapi.SetupDiGetDeviceRegistryPropertyW.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(SP_DEVINFO_DATA),
            wintypes.DWORD,
            ctypes.POINTER(wintypes.ULONG),
            ctypes.POINTER(ctypes.c_ubyte),
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        self.setupapi.SetupDiGetDeviceRegistryPropertyW.restype = wintypes.BOOL
        self.setupapi.SetupDiGetDevicePropertyW.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(SP_DEVINFO_DATA),
            ctypes.POINTER(DEVPROPKEY),
            ctypes.POINTER(wintypes.ULONG),
            ctypes.POINTER(ctypes.c_ubyte),
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.DWORD,
        ]
        self.setupapi.SetupDiGetDevicePropertyW.restype = wintypes.BOOL
        self.setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
        self.setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL
        self.cfg.CM_Get_Parent.argtypes = [
            ctypes.POINTER(wintypes.DWORD),
            wintypes.DWORD,
            wintypes.ULONG,
        ]
        self.cfg.CM_Get_Parent.restype = wintypes.DWORD
        self.cfg.CM_Get_Device_IDW.argtypes = [
            wintypes.DWORD,
            wintypes.LPWSTR,
            wintypes.ULONG,
            wintypes.ULONG,
        ]
        self.cfg.CM_Get_Device_IDW.restype = wintypes.DWORD
        self.cfg.CM_Locate_DevNodeW.argtypes = [
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPCWSTR,
            wintypes.ULONG,
        ]
        self.cfg.CM_Locate_DevNodeW.restype = wintypes.DWORD
        self.cfg.CM_Get_DevNode_PropertyW.argtypes = [
            wintypes.DWORD,
            ctypes.POINTER(DEVPROPKEY),
            ctypes.POINTER(wintypes.ULONG),
            ctypes.POINTER(ctypes.c_ubyte),
            ctypes.POINTER(wintypes.ULONG),
            wintypes.ULONG,
        ]
        self.cfg.CM_Get_DevNode_PropertyW.restype = wintypes.DWORD

    def registry_property(self, dev_info: int, data: SP_DEVINFO_DATA, code: int) -> str:
        buf = ctypes.create_string_buffer(2048)
        required = wintypes.DWORD()
        ok = self.setupapi.SetupDiGetDeviceRegistryPropertyW(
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

    def container_id(self, dev_info: int, data: SP_DEVINFO_DATA) -> str:
        raw = self.device_property(dev_info, data, DEVPKEY_DEVICE_CONTAINERID)
        if raw is None:
            return ""
        return raw.hex()

    def device_property(
        self, dev_info: int, data: SP_DEVINFO_DATA, key: DEVPROPKEY
    ) -> bytes | None:
        buf = ctypes.create_string_buffer(256)
        prop_type = wintypes.ULONG()
        required = wintypes.DWORD()
        ok = self.setupapi.SetupDiGetDevicePropertyW(
            dev_info,
            ctypes.byref(data),
            ctypes.byref(key),
            ctypes.byref(prop_type),
            ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)),
            len(buf),
            ctypes.byref(required),
            0,
        )
        if not ok or required.value > len(buf):
            return None
        return bytes(buf.raw[: required.value])

    def parent_chain(self, devinst: int) -> tuple[str, ...]:
        parents: list[str] = []
        current = devinst
        for _ in range(12):
            parent = wintypes.DWORD()
            if self.cfg.CM_Get_Parent(ctypes.byref(parent), current, 0) != _CR_SUCCESS:
                break
            buf = ctypes.create_unicode_buffer(1024)
            if self.cfg.CM_Get_Device_IDW(parent.value, buf, len(buf), 0) != _CR_SUCCESS:
                break
            parents.append(buf.value)
            current = parent.value
        return tuple(parents)


_api: _SetupApi | None = None


def _setupapi() -> _SetupApi:
    global _api
    if os.name != "nt":
        raise OSError("Windows PnP APIs are unavailable on this platform")
    if _api is None:
        _api = _SetupApi()
    return _api


def enumerate_present_pnp() -> tuple[PnpNode, ...]:
    """Enumerate every present PnP node without opening any device handle."""
    api = _setupapi()
    dev_info = api.setupapi.SetupDiGetClassDevsW(
        None, None, None, _DIGCF_PRESENT | _DIGCF_ALLCLASSES
    )
    if not dev_info or dev_info == wintypes.HANDLE(-1).value:
        return ()
    nodes: list[PnpNode] = []
    try:
        index = 0
        while True:
            data = SP_DEVINFO_DATA()
            data.cbSize = ctypes.sizeof(data)
            if not api.setupapi.SetupDiEnumDeviceInfo(dev_info, index, ctypes.byref(data)):
                break
            index += 1
            buf = ctypes.create_unicode_buffer(1024)
            required = wintypes.DWORD()
            if not api.setupapi.SetupDiGetDeviceInstanceIdW(
                dev_info, ctypes.byref(data), buf, len(buf), ctypes.byref(required)
            ):
                continue
            instance_id = buf.value
            if not instance_id:
                continue
            nodes.append(
                PnpNode(
                    instance_id=instance_id,
                    class_name=api.registry_property(dev_info, data, _SPDRP_CLASS),
                    friendly_name=api.registry_property(dev_info, data, _SPDRP_FRIENDLYNAME),
                    description=api.registry_property(dev_info, data, _SPDRP_DEVICEDESC),
                    container_id=api.container_id(dev_info, data),
                    parent_chain=api.parent_chain(data.DevInst),
                )
            )
    finally:
        api.setupapi.SetupDiDestroyDeviceInfoList(dev_info)
    return tuple(nodes)


def read_devnode_property(
    instance_id: str, key: DEVPROPKEY = DEVPKEY_BLUETOOTH_BATTERY
) -> bytes | None:
    """Read a typed property directly from a DEVINST (no open device handle)."""
    api = _setupapi()
    devinst = wintypes.DWORD()
    if api.cfg.CM_Locate_DevNodeW(
        ctypes.byref(devinst), instance_id, _CM_LOCATE_DEVNODE_NORMAL
    ) != _CR_SUCCESS:
        return None
    buf = ctypes.create_string_buffer(256)
    prop_type = wintypes.ULONG()
    size = wintypes.ULONG(len(buf))
    result = api.cfg.CM_Get_DevNode_PropertyW(
        devinst.value,
        ctypes.byref(key),
        ctypes.byref(prop_type),
        ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)),
        ctypes.byref(size),
        0,
    )
    if result != _CR_SUCCESS or size.value > len(buf):
        return None
    return bytes(buf.raw[: size.value])


def instance_id_from_hid_path(path: bytes | str) -> str:
    """Convert ``\\\\?\\HID#VID_...#instance#{guid}`` to the PnP instance id."""
    text = path.decode("ascii", errors="ignore") if isinstance(path, bytes) else str(path)
    parts = text.split("#")
    if len(parts) < 4 or not parts[0].upper().endswith("HID"):
        return ""
    enumerator = parts[0].rsplit("\\", 1)[-1]
    return f"{enumerator}\\{parts[1]}\\{parts[2]}"


def parse_pnp_byte_property(raw: bytes | None) -> int | None:
    """Parse a byte/DWORD percentage property and reject invalid ranges."""
    if raw is None:
        return None
    if len(raw) == 1:
        value = raw[0]
    elif len(raw) == 4:
        value = int.from_bytes(raw, "little")
    else:
        return None
    return value if 0 <= value <= 100 else None
