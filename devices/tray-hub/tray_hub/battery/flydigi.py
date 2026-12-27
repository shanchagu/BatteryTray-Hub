"""Read-only Flydigi battery data from Space Station's local service pipe.

Some Flydigi pads in 2.4G XInput mode (for example Direwolf 4) enumerate as a
standard Xbox 360 controller (045E:028E).  That HID collection has no vendor
output report and no standard battery field, so reading it directly is not
possible without the vendor's privileged filter driver.  Flydigi Space Station
already knows the battery and exposes it to local tools on
``\\\\.\\pipe\\fcs.sock``.  This module is a small read-only client for that
pipe: one GetConnectedDevices request, no Init, no settings commands, and the
pipe handle is closed after every sample.

Protocol reference (independent implementations):
https://github.com/wutong233/flydigi-battery
https://github.com/xzy-nine/device-battery-lib
"""

from __future__ import annotations

import ctypes
import gzip
import re
import struct
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Protocol

PIPE_PATH = r"\\.\pipe\fcs.sock"
PROTOCOL_HEADER = b"FDG_PROTOCOL\n"
CMD_GET_CONNECTED_DEVICES = 4097
REQUEST_PAYLOAD = bytes([0x08, 0x81, 0x20, 0x1A, 0x00])
MAX_FRAME_BYTES = 32 * 1024 * 1024
MAX_HEADER_BYTES = 64


class FlydigiServiceError(RuntimeError):
    """Base error for the local Space Station data channel."""


class FlydigiServiceUnavailable(FlydigiServiceError):
    """The Space Station service or its pipe is not present."""


class FlydigiServiceBusy(FlydigiServiceError):
    """The pipe exists but is occupied/timed out."""


class FlydigiProtocolError(FlydigiServiceError):
    """The service answered with a malformed frame or protobuf."""


@dataclass(frozen=True)
class FlydigiServiceDevice:
    product_name: str
    device_code: str
    uid: str
    category: int
    connect_type: int
    battery_level: int | None
    is_connected: bool
    vendor_id: int = 0
    product_id: int = 0

    @property
    def battery_percent(self) -> int | None:
        # Direwolf 4's legacy channel reports 0..5 in 20 % steps.  Some newer
        # models use six steps; clamping at five keeps either at 0..100.
        # Level zero is treated as unknown because sleeping pads also answer 0.
        if not self.is_connected or not self.battery_level or self.battery_level <= 0:
            return None
        return min(self.battery_level, 5) * 20

    @property
    def charging(self) -> bool | None:
        if self.connect_type == 1:  # wired
            return True
        if self.connect_type in (2, 3):  # 2.4G receiver / Bluetooth
            return False
        return None


def build_request_frame() -> bytes:
    return PROTOCOL_HEADER + struct.pack("<i", len(REQUEST_PAYLOAD)) + REQUEST_PAYLOAD


def _read_varint(data: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 0
    for _ in range(10):
        if pos >= len(data):
            raise FlydigiProtocolError("protobuf varint truncated")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if byte & 0x80 == 0:
            return value, pos
        shift += 7
    raise FlydigiProtocolError("protobuf varint too long")


def _parse_fields(data: bytes) -> list[tuple[int, int, int | bytes]]:
    fields: list[tuple[int, int, int | bytes]] = []
    pos = 0
    while pos < len(data):
        tag, pos = _read_varint(data, pos)
        number = tag >> 3
        wire = tag & 7
        if number == 0:
            raise FlydigiProtocolError("protobuf field number 0")
        if wire == 0:
            value, pos = _read_varint(data, pos)
            fields.append((number, wire, value))
        elif wire == 1:
            if pos + 8 > len(data):
                raise FlydigiProtocolError("protobuf fixed64 truncated")
            pos += 8
        elif wire == 2:
            length, pos = _read_varint(data, pos)
            if length < 0 or pos + length > len(data):
                raise FlydigiProtocolError("protobuf length-delimited field truncated")
            fields.append((number, wire, data[pos : pos + length]))
            pos += length
        elif wire == 5:
            if pos + 4 > len(data):
                raise FlydigiProtocolError("protobuf fixed32 truncated")
            pos += 4
        else:
            raise FlydigiProtocolError(f"unsupported protobuf wire type {wire}")
    return fields


def _text(value: int | bytes) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _uid(value: int | bytes) -> str:
    if not isinstance(value, bytes):
        return str(value)
    text = value.decode("ascii", errors="ignore").strip()
    if re.fullmatch(r"[0-9A-Fa-f]{16,64}", text):
        return text.lower()
    return value.hex()


def _parse_device(data: bytes) -> FlydigiServiceDevice | None:
    product_name = ""
    device_code = ""
    uid = ""
    category = 0
    connect_type = 0
    battery: int | None = None
    connected = False
    vendor_id = 0
    product_id = 0
    for number, wire, value in _parse_fields(data):
        if number == 1 and wire == 2:
            product_name = _text(value)
        elif number == 2 and wire == 0:
            category = int(value)
        elif number == 3 and wire == 0:
            connect_type = int(value)
        elif number == 4 and wire == 2:
            device_code = _text(value)
        elif number == 7 and wire == 2:
            uid = _uid(value)
        elif number == 8 and wire == 0:
            connected = bool(value)
        elif number == 9 and wire == 0:
            battery = int(value)
        elif number == 11 and wire == 0:
            vendor_id = int(value)
        elif number == 12 and wire == 0:
            product_id = int(value)
    if not uid:
        return None
    return FlydigiServiceDevice(
        product_name=product_name,
        device_code=device_code,
        uid=uid,
        category=category,
        connect_type=connect_type,
        battery_level=battery,
        is_connected=connected,
        vendor_id=vendor_id,
        product_id=product_id,
    )


def parse_ipc_response(data: bytes) -> list[FlydigiServiceDevice]:
    """Decode the GetConnectedDevices IpcResult protobuf."""
    devices: list[FlydigiServiceDevice] = []
    for number, wire, value in _parse_fields(data):
        if number == 3 and wire == 0 and int(value) != 0:
            raise FlydigiProtocolError(f"service returned error code {value}")
        if number != 5 or wire != 2:
            continue
        for inner_number, inner_wire, inner_value in _parse_fields(value):
            if inner_number == 1 and inner_wire == 2:
                device = _parse_device(inner_value)
                if device is not None:
                    devices.append(device)
    return devices


def try_parse_fdg_frame(data: bytes) -> tuple[bytes, int] | None:
    """Return ``(payload, consumed_bytes)`` for one complete service frame.

    ``None`` means more bytes are needed.  Handles all three frame kinds the
    Space Station service may send: plain, chunked and gzip-compressed.
    """
    header_end = data.find(b"\n")
    if header_end < 0:
        if len(data) > MAX_HEADER_BYTES:
            raise FlydigiProtocolError("frame header too long")
        return None
    if header_end > MAX_HEADER_BYTES:
        raise FlydigiProtocolError("frame header too long")
    header = data[:header_end].strip()
    pos = header_end + 1

    if header == b"FDG_PROTOCOL":
        if pos + 4 > len(data):
            return None
        length = struct.unpack_from("<i", data, pos)[0]
        if length < 0 or length > MAX_FRAME_BYTES:
            raise FlydigiProtocolError(f"invalid frame length {length}")
        end = pos + 4 + length
        if len(data) < end:
            return None
        return data[pos + 4 : end], end

    if header == b"FDG_CHUNK":
        if pos + 8 > len(data):
            return None
        total = struct.unpack_from("<i", data, pos)[0]
        count = struct.unpack_from("<i", data, pos + 4)[0]
        if total < 0 or total > MAX_FRAME_BYTES:
            raise FlydigiProtocolError(f"invalid chunk total {total}")
        if count <= 0 or count > 65535:
            raise FlydigiProtocolError(f"invalid chunk count {count}")
        cursor = pos + 8
        chunks: list[bytes] = []
        for _ in range(count):
            if cursor + 4 > len(data):
                return None
            length = struct.unpack_from("<i", data, cursor)[0]
            cursor += 4
            if length < 0 or length > MAX_FRAME_BYTES:
                raise FlydigiProtocolError(f"invalid chunk length {length}")
            if cursor + length > len(data):
                return None
            chunks.append(data[cursor : cursor + length])
            cursor += length
        return b"".join(chunks), cursor

    if header == b"FDG_COMPRESSED":
        if pos + 4 > len(data):
            return None
        length = struct.unpack_from("<i", data, pos)[0]
        if length < 0 or length > MAX_FRAME_BYTES:
            raise FlydigiProtocolError(f"invalid compressed length {length}")
        end = pos + 4 + length
        if len(data) < end:
            return None
        try:
            payload = gzip.decompress(data[pos + 4 : end])
        except OSError as exc:
            raise FlydigiProtocolError(f"invalid gzip frame: {exc}") from exc
        return payload, end

    raise FlydigiProtocolError(
        f"unknown service frame header {header[:40]!r}"
    )


class FlydigiPipeTransport(Protocol):
    def exchange(self, frame: bytes, timeout: float) -> bytes:
        ...


class _Win32PipeTransport:
    """Synchronous Win32 named-pipe client with bounded waits."""

    _GENERIC_READ = 0x80000000
    _GENERIC_WRITE = 0x40000000
    _OPEN_EXISTING = 3
    _FILE_ATTRIBUTE_NORMAL = 0x80
    _INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    _ERROR_FILE_NOT_FOUND = 2
    _ERROR_PATH_NOT_FOUND = 3
    _ERROR_ACCESS_DENIED = 5
    _ERROR_PIPE_BUSY = 231

    def __init__(self, name: str = PIPE_PATH) -> None:
        self.name = name
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        ]
        self.kernel32.CreateFileW.restype = wintypes.HANDLE
        self.kernel32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
        self.kernel32.WaitNamedPipeW.restype = wintypes.BOOL
        self.kernel32.PeekNamedPipe.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
        ]
        self.kernel32.PeekNamedPipe.restype = wintypes.BOOL
        self.kernel32.ReadFile.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        ]
        self.kernel32.ReadFile.restype = wintypes.BOOL
        self.kernel32.WriteFile.argtypes = [
            wintypes.HANDLE,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.c_void_p,
        ]
        self.kernel32.WriteFile.restype = wintypes.BOOL
        self.kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel32.CloseHandle.restype = wintypes.BOOL

    def _open(self, deadline: float) -> int:
        while True:
            handle = self.kernel32.CreateFileW(
                self.name,
                self._GENERIC_READ | self._GENERIC_WRITE,
                0,
                None,
                self._OPEN_EXISTING,
                self._FILE_ATTRIBUTE_NORMAL,
                None,
            )
            if handle and handle != self._INVALID_HANDLE_VALUE:
                return int(handle)
            error = ctypes.get_last_error()
            if error in (self._ERROR_FILE_NOT_FOUND, self._ERROR_PATH_NOT_FOUND):
                raise FlydigiServiceUnavailable(
                    "未检测到飞智空间站后台服务（fcs.sock 不存在）"
                )
            if error == self._ERROR_ACCESS_DENIED:
                raise FlydigiServiceError("飞智空间站管道拒绝访问")
            if error == self._ERROR_PIPE_BUSY:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise FlydigiServiceBusy("飞智空间站管道正忙或被空间站 App 占用")
                wait_ms = max(1, min(200, int(remaining * 1000)))
                self.kernel32.WaitNamedPipeW(self.name, wait_ms)
                continue
            raise FlydigiServiceError(f"打开飞智空间站管道失败：Win32 错误 {error}")

    def _read_available(self, handle: int, wait_seconds: float) -> bytes:
        wait_deadline = time.monotonic() + max(0.0, wait_seconds)
        available = wintypes.DWORD()
        while True:
            ok = self.kernel32.PeekNamedPipe(
                handle, None, 0, None, ctypes.byref(available), None
            )
            if ok and available.value:
                break
            if not ok:
                raise FlydigiServiceError(
                    f"读取飞智空间站管道失败：Win32 错误 {ctypes.get_last_error()}"
                )
            if time.monotonic() >= wait_deadline:
                raise FlydigiServiceBusy("等待飞智空间站响应超时")
            time.sleep(0.005)
        size = min(int(available.value), 65536)
        buffer = ctypes.create_string_buffer(size)
        read = wintypes.DWORD()
        if not self.kernel32.ReadFile(
            handle, buffer, size, ctypes.byref(read), None
        ):
            raise FlydigiServiceError(
                f"读取飞智空间站管道失败：Win32 错误 {ctypes.get_last_error()}"
            )
        if read.value == 0:
            raise FlydigiServiceError("飞智空间站提前关闭了管道")
        return buffer.raw[: read.value]

    def _write_all(self, handle: int, data: bytes) -> None:
        offset = 0
        while offset < len(data):
            view = data[offset:]
            written = wintypes.DWORD()
            buffer = ctypes.create_string_buffer(view)
            if not self.kernel32.WriteFile(
                handle, buffer, len(view), ctypes.byref(written), None
            ):
                raise FlydigiServiceError(
                    f"写入飞智空间站管道失败：Win32 错误 {ctypes.get_last_error()}"
                )
            if written.value <= 0:
                raise FlydigiServiceError("飞智空间站管道写入 0 字节")
            offset += written.value

    def exchange(self, frame: bytes, timeout: float) -> bytes:
        deadline = time.monotonic() + max(0.1, timeout)
        handle = self._open(deadline)
        buffer = b""
        try:
            self._write_all(handle, frame)
            while True:
                parsed = try_parse_fdg_frame(buffer)
                if parsed is not None:
                    payload, _ = parsed
                    return payload
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise FlydigiServiceBusy("等待飞智空间站响应超时")
                buffer += self._read_available(handle, remaining)
        finally:
            self.kernel32.CloseHandle(handle)


class FlydigiServiceReader:
    """Fetch the connected-device list from Space Station (read-only)."""

    def __init__(self, transport: FlydigiPipeTransport | None = None) -> None:
        self.transport = transport or _Win32PipeTransport()

    def connected_devices(self, timeout: float = 2.0) -> list[FlydigiServiceDevice]:
        body = self.transport.exchange(build_request_frame(), timeout)
        return parse_ipc_response(body)
