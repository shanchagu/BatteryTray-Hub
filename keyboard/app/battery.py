"""Read battery levels from the Compx 3554:FA09 2.4G keyboard receiver.

Channel and protocol
--------------------
The receiver exposes a vendor HID collection ``FF02:0002`` with numbered
report ``0x13`` (19 payload bytes, 20 bytes with the report id, interrupt-IN
and interrupt-OUT).  The "BY" battery exchange is read-only:

    request   13 4A 01 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 5E
    reply     13 4A 01 00 <meta> <percent> <flags> ... <checksum>

* last byte of the request = byte sum of the first 19 bytes
* ``percent`` is reply byte 5 and must be 1..100; 0 means the keyboard is
  asleep / not reachable behind the receiver, never a real 0 %
* the reply must echo command ``0x4A`` with status ``01 00`` and its last
  byte must equal the byte sum of the first 19 bytes (verified on this unit)
* ``flags`` semantics are model specific; for models without a proven flag
  mapping (including the unit tested here) charging state is unknown.

This receiver is shared by many keyboard brands.  Unknown models use the
generic 4A read, so the tool never guesses a brand name from the model code.

Why not the Feature report 0x06 fallback?
-----------------------------------------
The same receiver answers a Feature report 0x06 query whose byte 3 reads
100 on this unit, but the community (myfinder-device-battery #224) later
confirmed by discharge comparison that this field does not track battery
level and disabled it.  This tool therefore never uses it.

Protocol reference: myfinder-device-battery ``engine/by_keyboard.py`` and
``engine/providers/mchose_by_keyboard.py`` (generic FA09 0x4A read), plus
independent live captures on this receiver.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import hid

VID = 0x3554
RECEIVER_PID = 0xFA09
PID = RECEIVER_PID  # short alias

CMD_USAGE_PAGE = 0xFF02
USAGE = 0x0002
REPORT_ID = 0x13
REPORT_BYTES = 20

CHANNEL_LABEL = "2.4G 接收器"
MODEL_NAME = "凌豹 2.4G 无线键盘（3554:FA09）"
NO_DEVICE_NOTE = "未找到 2.4G 键盘接收器（3554:FA09）"
ASLEEP_NOTE = "键盘休眠或未响应，按任意键唤醒后会更新"
INCOMPLETE_NOTE = "接收器接口不完整"
DESCRIPTOR_NOTE = "接收器报告格式不匹配"
SEND_FALLBACK_NOTE = "电量查询发送失败"


@dataclass(frozen=True)
class Reading:
    """One battery read attempt."""

    percent: int | None
    charging: bool | None
    connected: bool | None
    raw: bytes = b""
    note: str = ""
    channel: str = ""


def build_query() -> bytes:
    """Fixed read-only BY battery request (20 bytes incl. report id)."""
    frame = bytearray(REPORT_BYTES)
    frame[0] = REPORT_ID
    frame[1] = 0x4A
    frame[2] = 0x01
    frame[19] = sum(frame[:19]) & 0xFF
    return bytes(frame)


def supports_by_layout(descriptor: bytes) -> bool:
    """True when the report descriptor declares report 0x13, 19-byte IN+OUT."""
    if not descriptor:
        return False
    return (
        bytes([0x85, REPORT_ID]) in descriptor
        and bytes([0x95, 0x13]) in descriptor
        and bytes([0x81, 0x00]) in descriptor
        and bytes([0x91, 0x00]) in descriptor
    )


def parse_reply(raw: bytes) -> Reading | None:
    """Parse one BY notification; return None for anything unusable."""
    data = bytes(raw)
    if len(data) == REPORT_BYTES and data[0] == REPORT_ID:
        frame = data
    elif len(data) == REPORT_BYTES - 1:
        frame = bytes([REPORT_ID]) + data
    else:
        return None
    if (
        frame[0] != REPORT_ID
        or frame[1] != 0x4A
        or frame[2] != 0x01
        or frame[3] != 0x00
    ):
        return None
    if frame == build_query():
        return None
    if (sum(frame[:19]) & 0xFF) != frame[19]:
        return None
    level = frame[5]
    if level == 0:
        # A sleeping keyboard behind a live receiver reports zero; do not
        # publish it as a real battery percentage.
        return Reading(None, None, True, frame, ASLEEP_NOTE, CHANNEL_LABEL)
    if not 1 <= level <= 100:
        return None
    return Reading(level, None, True, frame, "", CHANNEL_LABEL)


def _pick(infos: list[dict]) -> dict | None:
    for info in infos:
        if info.get("usage_page") == CMD_USAGE_PAGE and info.get("usage") == USAGE:
            return info
    return None


def _flush(dev: hid.device, length: int, limit: int = 64) -> None:
    """Discard already-queued input reports without blocking."""
    for _ in range(limit):
        try:
            if not dev.read(length):
                return
        except OSError:
            return


def _close(dev: hid.device | None) -> None:
    if dev is None:
        return
    try:
        dev.close()
    except Exception:
        pass


class KeyboardBatteryReader:
    """Queries the FF02:0002 BY channel of one 3554:FA09 receiver."""

    def __init__(self, vid: int = VID, pid: int = RECEIVER_PID, timeout: float = 2.5) -> None:
        self.vid = vid
        self.pid = pid
        self.timeout = timeout

    def enumerate_channels(self) -> list[dict]:
        try:
            return list(hid.enumerate(self.vid, self.pid))
        except OSError:
            return []

    def channel_signature(self) -> tuple[tuple[int, object], ...]:
        """Cheap topology fingerprint used to notice plug / unplug events."""
        info = _pick(self.enumerate_channels())
        if info is None:
            return ()
        return ((self.pid, info.get("path")),)

    def read_battery(self, timeout: float | None = None) -> Reading:
        """Send one read-only status query and wait for a battery reply."""
        timeout = self.timeout if timeout is None else timeout
        infos = self.enumerate_channels()
        if not infos:
            return Reading(None, None, False, note=NO_DEVICE_NOTE)
        info = _pick(infos)
        if info is None:
            return Reading(None, None, True, note=INCOMPLETE_NOTE, channel=CHANNEL_LABEL)
        dev = hid.device()
        try:
            dev.open_path(info["path"])
            try:
                descriptor = bytes(dev.get_report_descriptor())
            except OSError:
                descriptor = b""
            if not supports_by_layout(descriptor):
                return Reading(
                    None, None, True, note=DESCRIPTOR_NOTE, channel=CHANNEL_LABEL
                )
            dev.set_nonblocking(True)
            _flush(dev, 64)
            query = build_query()
            written = dev.write(query)
            if not isinstance(written, int) or written < len(query):
                return Reading(
                    None, None, True, note=SEND_FALLBACK_NOTE, channel=CHANNEL_LABEL
                )
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                raw = dev.read(64)
                if raw:
                    reading = parse_reply(bytes(raw))
                    if reading is not None:
                        return reading
                else:
                    time.sleep(0.01)
            return Reading(
                None,
                None,
                True,
                raw=query,
                note=ASLEEP_NOTE,
                channel=CHANNEL_LABEL,
            )
        except OSError as exc:
            return Reading(
                None, None, True, note=f"设备访问失败：{exc}", channel=CHANNEL_LABEL
            )
        finally:
            _close(dev)
