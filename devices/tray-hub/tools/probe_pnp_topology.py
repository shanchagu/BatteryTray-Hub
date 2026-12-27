"""Read-only probe: print HID PnP containers and parent chains.

Used while checking how multiple identical 2.4G receivers can be grouped and
how their full device paths look on this host.  No device handles are opened.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

import hid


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


DEVPKEY_CONTAINER = DEVPROPKEY(guid("8c7ed206-3f8a-4827-b3ab-ae9e1faefc6c"), 2)
DIGCF_PRESENT = 0x2
DIGCF_ALLCLASSES = 0x4
ERROR_NO_MORE_ITEMS = 259

setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
cfg = ctypes.WinDLL("cfgmgr32", use_last_error=True)

setupapi.SetupDiGetClassDevsW.argtypes = [
    ctypes.POINTER(GUID), wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD
]
setupapi.SetupDiGetClassDevsW.restype = wintypes.HANDLE
setupapi.SetupDiEnumDeviceInfo.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(SP_DEVINFO_DATA)
]
setupapi.SetupDiEnumDeviceInfo.restype = wintypes.BOOL
setupapi.SetupDiGetDeviceInstanceIdW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(SP_DEVINFO_DATA),
    wintypes.LPWSTR,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
setupapi.SetupDiGetDeviceInstanceIdW.restype = wintypes.BOOL
setupapi.SetupDiGetDevicePropertyW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(SP_DEVINFO_DATA),
    ctypes.POINTER(DEVPROPKEY),
    ctypes.POINTER(wintypes.ULONG),
    ctypes.POINTER(ctypes.c_ubyte),
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.DWORD,
]
setupapi.SetupDiGetDevicePropertyW.restype = wintypes.BOOL
setupapi.SetupDiDestroyDeviceInfoList.argtypes = [wintypes.HANDLE]
setupapi.SetupDiDestroyDeviceInfoList.restype = wintypes.BOOL
cfg.CM_Get_Parent.argtypes = [
    ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, wintypes.ULONG
]
cfg.CM_Get_Parent.restype = wintypes.DWORD
cfg.CM_Get_Device_IDW.argtypes = [
    wintypes.DWORD, wintypes.LPWSTR, wintypes.ULONG, wintypes.ULONG
]
cfg.CM_Get_Device_IDW.restype = wintypes.DWORD


def instance_id(dev_info, data):
    buf = ctypes.create_unicode_buffer(1024)
    required = wintypes.DWORD()
    if not setupapi.SetupDiGetDeviceInstanceIdW(
        dev_info, ctypes.byref(data), buf, len(buf), ctypes.byref(required)
    ):
        return ""
    return buf.value


def container_id(dev_info, data):
    buf = ctypes.create_string_buffer(16)
    prop_type = wintypes.ULONG()
    required = wintypes.DWORD()
    if setupapi.SetupDiGetDevicePropertyW(
        dev_info,
        ctypes.byref(data),
        ctypes.byref(DEVPKEY_CONTAINER),
        ctypes.byref(prop_type),
        ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)),
        len(buf),
        ctypes.byref(required),
        0,
    ):
        return buf.raw[: required.value].hex()
    return ""


def parent_chain(devinst):
    parts = []
    current = devinst
    for _ in range(8):
        parent = wintypes.DWORD()
        if cfg.CM_Get_Parent(ctypes.byref(parent), current, 0) != 0:
            break
        buf = ctypes.create_unicode_buffer(1024)
        if cfg.CM_Get_Device_IDW(parent.value, buf, len(buf), 0) != 0:
            break
        parts.append(buf.value)
        current = parent.value
    return parts


def pnp_records():
    out = {}
    dev_info = setupapi.SetupDiGetClassDevsW(
        None, None, None, DIGCF_PRESENT | DIGCF_ALLCLASSES
    )
    if not dev_info or dev_info == wintypes.HANDLE(-1).value:
        return out
    try:
        index = 0
        while True:
            data = SP_DEVINFO_DATA()
            data.cbSize = ctypes.sizeof(data)
            if not setupapi.SetupDiEnumDeviceInfo(dev_info, index, ctypes.byref(data)):
                break
            index += 1
            inst = instance_id(dev_info, data)
            if not inst:
                continue
            out[inst.upper()] = {
                "instance_id": inst,
                "container": container_id(dev_info, data),
                "parents": parent_chain(data.DevInst),
            }
    finally:
        setupapi.SetupDiDestroyDeviceInfoList(dev_info)
    return out


def hid_path_to_instance(path: bytes) -> str:
    text = bytes(path).decode("ascii", errors="ignore")
    parts = text.split("#")
    if len(parts) < 4 or not parts[0].upper().endswith("HID"):
        return ""
    enumerator = parts[0].rsplit("\\", 1)[-1]
    return f"{enumerator}\\{parts[1]}\\{parts[2]}".upper()


def main():
    records = pnp_records()
    for info in hid.enumerate():
        if (info.get("vendor_id"), info.get("product_id")) not in (
            (0x1956, 0x3031),
            (0x3554, 0xFA09),
        ):
            continue
        path = bytes(info["path"]).decode("ascii", errors="ignore")
        inst = hid_path_to_instance(info["path"])
        record = records.get(inst)
        print(
            f"{info['vendor_id']:04X}:{info['product_id']:04X} "
            f"page={info.get('usage_page'):04X} usage={info.get('usage'):04X} "
            f"path={path}"
        )
        if record:
            print(f"  instance={record['instance_id']}")
            print(f"  container={record['container']}")
            print(f"  parents={record['parents']}")
        else:
            print(f"  NO PNP RECORD for {inst}")


if __name__ == "__main__":
    main()
