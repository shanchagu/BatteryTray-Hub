"""Read battery levels from the A4Tech / Bloody 1956 mouse.

Two HID nodes implement the same read-only battery protocol on this mouse:

* ``1956:3031`` - the 2.4G receiver.  Present when only the dongle is plugged
  in (including when the cable goes to a charger, not to the PC).
* ``1956:3065`` - the USB wired mouse ("Wired Gaming Mouse").  Present when a
  data-capable cable connects the mouse to the PC; it exposes the same
  ``FF02:0001`` command and ``FF01:0001`` input collections and answers with
  ``06 56 <percent> <charging>``.

When the cable is attached the receiver disappears from the HID tree, so the
wired node is the active channel and is read first.  While it is present the
receiver is not polled.  If a wired node is present but does not answer the
protocol (a multi-mode firmware that only exposes standard HID while charging),
the reader reports the fallback note instead of "receiver not found".

The protocol below was reverse engineered by the community and is described in
https://github.com/krisgfx9/Wireless-Device-Battery-Monitor/pull/4559
(merged; tested on a Bloody R72 Ultra, 1956:3031, Windows 11).

The 0x80 model reply only carries a shared platform model_id (0x01 on this
unit), not a unique retail model name.  The community reference unit returned
0x01 as a Bloody R72 Ultra, while this unit is an A4Tech / 双飞燕 RM65 Ultra
轻量化.  Windows also only exposes the generic product string "Wired Gaming
Mouse".  MODEL_NAMES below is therefore a local display label, not a unique
hardware identifier.  The wired node's model reply is all zeroes, so a model
id of 0 is treated as unknown and does not overwrite a known name.

Only short, read-only status requests are sent: no settings, lighting,
firmware or pairing data are touched.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, replace

import hid

VID = 0x1956
RECEIVER_PID = 0x3031
WIRED_PID = 0x3065
PID = RECEIVER_PID  # backwards-compatible name for the original receiver

CMD_USAGE_PAGE = 0xFF02
IN_USAGE_PAGE = 0xFF01
USAGE = 0x0001

# Feature report (report id 0): ask for an immediate status burst.
STATUS_QUERY = bytes([0x00, 0x80, 0xFF, 0x00, 0x00, 0x00, 0x00, 0x00, 0x80])
# Feature report (report id 0): read firmware / model / RF link state.
MODEL_QUERY = bytes([0x00, 0x80, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x7F])

MODEL_NAMES = {0x01: "双飞燕 RM65 Ultra 轻量化"}

WIRED_FALLBACK_NOTE = "USB 有线连接中（充电中）"
NO_DEVICE_NOTE = "未找到接收器或 USB 有线鼠标"


@dataclass(frozen=True)
class Channel:
    """One HID node that can answer the battery protocol."""

    pid: int
    label: str
    wired: bool


WIRED_CHANNEL = Channel(WIRED_PID, "USB 有线", True)
RECEIVER_CHANNEL = Channel(RECEIVER_PID, "2.4G 接收器", False)
# Query order.  A data-capable USB cable makes the wired node the active
# channel; while it is present the receiver is left alone.
CHANNELS = (WIRED_CHANNEL, RECEIVER_CHANNEL)


@dataclass(frozen=True)
class Reading:
    """One battery read attempt."""

    percent: int | None
    charging: bool | None
    connected: bool | None
    raw: bytes = b""
    note: str = ""
    channel: str = ""


@dataclass(frozen=True)
class ModelInfo:
    model_id: int | None
    rf_connected: bool
    firmware: str = ""

    @property
    def name(self) -> str:
        return MODEL_NAMES.get(self.model_id, "双飞燕无线鼠标")


def _pick(infos: list[dict], usage_page: int) -> dict | None:
    for info in infos:
        if info.get("usage_page") == usage_page and info.get("usage") == USAGE:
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


def parse_model(raw: bytes) -> ModelInfo | None:
    """Parse the reply to MODEL_QUERY: 80 fw_hi fw_lo 00 model rf ..."""
    if len(raw) >= 6 and raw[0] == 0x80:
        return ModelInfo(
            model_id=raw[4],
            rf_connected=bool(raw[5]),
            firmware=f"{raw[1]:02x}{raw[2]:02x}",
        )
    return None


def parse_notification(raw: bytes) -> Reading | None:
    """Parse an 0xFF01 interrupt-IN notification.

    06 56 <percent> <charging> ...   battery level
    06 58 <dock_active> ...          dock state
    06 55 bb ...                     keepalive / end-of-burst marker
    """
    if len(raw) < 4 or raw[0] != 0x06:
        return None
    if raw[1] == 0x56:
        pct = raw[2] if raw[2] <= 100 else None
        charging = bool(raw[3]) if pct is not None else None
        note = "" if pct is not None else "鼠标休眠或未接入接收器"
        return Reading(pct, charging, True, bytes(raw), note)
    if raw[1] == 0x58:
        return Reading(None, False, True, bytes(raw), "dock")
    if raw[1] == 0x55:
        return Reading(None, None, True, bytes(raw), "keepalive")
    return None


class BloodyBatteryReader:
    """Reads the active node: USB wired first, otherwise the 2.4G receiver."""

    def __init__(self, vid: int = VID, pid: int | None = None, timeout: float = 2.5) -> None:
        self.vid = vid
        self.pid = RECEIVER_PID if pid is None else pid
        self.timeout = timeout

    def _enumerate_pid(self, pid: int) -> list[dict]:
        try:
            return list(hid.enumerate(self.vid, pid))
        except OSError:
            return []

    def enumerate_channels(self) -> list[tuple[Channel, list[dict]]]:
        """Return present channels in query-priority order with their HID infos."""
        channels: list[tuple[Channel, list[dict]]] = []
        for channel in CHANNELS:
            infos = self._enumerate_pid(channel.pid)
            if infos:
                channels.append((channel, infos))
        return channels

    def channel_signature(self) -> tuple[tuple[int, object, object], ...]:
        """Cheap topology fingerprint used to notice plug / unplug events."""
        signature: list[tuple[int, object, object]] = []
        for channel, infos in self.enumerate_channels():
            cmd_info = _pick(infos, CMD_USAGE_PAGE)
            in_info = _pick(infos, IN_USAGE_PAGE)
            signature.append(
                (
                    channel.pid,
                    cmd_info.get("path") if cmd_info else None,
                    in_info.get("path") if in_info else None,
                )
            )
        return tuple(signature)

    def _read_model(self, infos: list[dict], timeout: float) -> ModelInfo | None:
        cmd_info = _pick(infos, CMD_USAGE_PAGE)
        if cmd_info is None:
            return None
        dev = hid.device()
        try:
            dev.open_path(cmd_info["path"])
            dev.set_nonblocking(True)
            _flush(dev, 64)
            dev.send_feature_report(MODEL_QUERY)
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                raw = dev.read(64)
                if raw:
                    info = parse_model(bytes(raw))
                    if info is not None:
                        return info
                else:
                    time.sleep(0.01)
        except OSError:
            return None
        finally:
            _close(dev)
        return None

    def read_model(self, timeout: float = 1.2) -> ModelInfo | None:
        """Prefer the receiver's model reply; the wired node reports id 0."""
        last: ModelInfo | None = None
        for channel in (RECEIVER_CHANNEL, WIRED_CHANNEL):
            infos = self._enumerate_pid(channel.pid)
            if not infos:
                continue
            info = self._read_model(infos, timeout)
            if info is None:
                continue
            last = info
            if info.model_id not in (None, 0):
                return info
        return last

    def _read_reports(self, cmd_info: dict, in_info: dict, timeout: float) -> Reading:
        cmd = hid.device()
        inp = hid.device()
        opened = False
        try:
            cmd.open_path(cmd_info["path"])
            opened = True
            inp.open_path(in_info["path"])
            cmd.set_nonblocking(True)
            inp.set_nonblocking(True)
            _flush(inp, 8)
            _flush(cmd, 64)
            cmd.send_feature_report(STATUS_QUERY)

            fallback = Reading(None, None, True, note="等待电量上报超时")
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                raw = inp.read(8)
                if not raw:
                    time.sleep(0.01)
                    continue
                reading = parse_notification(bytes(raw))
                if reading is None:
                    continue
                if reading.percent is not None:
                    return reading
                if reading.note == "dock":
                    fallback = Reading(
                        None, False, True, reading.raw, "仅收到底座状态，尚无电量数据"
                    )
                elif reading.note == "keepalive":
                    fallback = reading
                elif reading.note:
                    fallback = reading
            return fallback
        except OSError as exc:
            return Reading(None, None, opened, note=f"设备访问失败：{exc}")
        finally:
            _close(cmd)
            _close(inp)

    @staticmethod
    def _wired_fallback(raw: bytes = b"") -> Reading:
        return Reading(
            None,
            True,
            True,
            raw,
            WIRED_FALLBACK_NOTE,
            WIRED_CHANNEL.label,
        )

    def read_battery(self, timeout: float | None = None) -> Reading:
        """Query the active channel once and wait for a battery notification."""
        timeout = self.timeout if timeout is None else timeout
        channels = self.enumerate_channels()
        if not channels:
            return Reading(None, None, False, note=NO_DEVICE_NOTE)

        channel, infos = channels[0]  # CHANNELS order: wired before receiver
        cmd_info = _pick(infos, CMD_USAGE_PAGE)
        in_info = _pick(infos, IN_USAGE_PAGE)
        if cmd_info is None or in_info is None:
            if channel.wired:
                # The wired node exists but does not expose the battery
                # protocol; do not fall through to receiver polling.
                return self._wired_fallback()
            return Reading(
                None,
                None,
                True,
                note="接收器接口不完整",
                channel=channel.label,
            )

        reading = replace(self._read_reports(cmd_info, in_info, timeout), channel=channel.label)
        if reading.percent is not None:
            return reading
        if channel.wired:
            if reading.note.startswith("设备访问失败"):
                return reading
            return self._wired_fallback(reading.raw)
        return reading
