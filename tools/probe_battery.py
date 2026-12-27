"""One-shot diagnostic probe for the 2.4G receiver and USB wired mouse nodes.

Enumerates both HID nodes supported by the tray app (``1956:3031`` 2.4G
receiver and ``1956:3065`` USB wired mouse), prints every matching HID path and
interface attribute, then sends the same read-only queries the tray app uses
to the currently active channel (USB wired first).

Protocol reference (community-tested on R72 Ultra, 1956:3031, Windows 11):
https://github.com/krisgfx9/Wireless-Device-Battery-Monitor/pull/4559

  command   usage 0xFF02:0x0001, feature report (9 bytes, report id 0x00)
            [00 80 FF 00 00 00 00 00 80] -> ask for an immediate status burst
  reply     usage 0xFF01:0x0001, interrupt IN (8 bytes)
            [06 56 <percent> <charging> ...]

This script only sends read-only status queries.  It prints every frame it
receives so a failed run still shows whether the device answered at all.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import hid

from app.battery import (
    CHANNELS,
    CMD_USAGE_PAGE,
    IN_USAGE_PAGE,
    MODEL_QUERY,
    NO_DEVICE_NOTE,
    STATUS_QUERY,
    USAGE,
    VID,
    WIRED_FALLBACK_NOTE,
    WIRED_CHANNEL,
)


def pick(infos, usage_page, usage=USAGE):
    for info in infos:
        if info.get("usage_page") == usage_page and info.get("usage") == usage:
            return info
    return None


def describe(data):
    if len(data) >= 4 and data[0] == 0x06 and data[1] == 0x56:
        pct = data[2]
        return f"BATTERY percent={pct if pct <= 100 else 'unknown(' + hex(pct) + ')'} charging={bool(data[3])}"
    if len(data) >= 3 and data[0] == 0x06 and data[1] == 0x58:
        return f"DOCK active={bool(data[2])}"
    if len(data) >= 6 and data[0] == 0x80:
        return f"MODEL fw={data[1]:02x}{data[2]:02x} model_id=0x{data[4]:02x} rf_connected={bool(data[5])}"
    return ""


def drain(dev, label, seconds, max_read=64):
    deadline = time.monotonic() + seconds
    got = []
    while time.monotonic() < deadline:
        try:
            data = dev.read(max_read)
        except OSError as exc:
            print(f"  [{label}] read error: {exc}")
            break
        if data:
            raw = bytes(data)
            got.append(raw)
            print(f"  [{label}] {raw.hex(' ')}  {describe(raw)}")
        else:
            time.sleep(0.02)
    return got


def main() -> int:
    active = None
    for channel in CHANNELS:
        infos = list(hid.enumerate(VID, channel.pid))
        print(
            f"=== {channel.label}: hid.enumerate({VID:#06x}, {channel.pid:#06x}) "
            f"-> {len(infos)} collections ==="
        )
        if not infos:
            print("  ABSENT")
            continue
        if active is None:
            active = (channel, infos)
        for i in sorted(
            infos,
            key=lambda d: (
                d.get("interface_number", 0),
                d.get("usage_page", 0),
                d.get("usage", 0),
            ),
        ):
            print(
                f"  usage_page={i.get('usage_page', 0):#06x} usage={i.get('usage', 0):#06x} "
                f"iface={i.get('interface_number')} release={i.get('release_number')} "
                f"product={i.get('product_string')!r} manufacturer={i.get('manufacturer_string')!r} "
                f"path={i.get('path')}"
            )
    if active is None:
        print(NO_DEVICE_NOTE)
        return 2

    channel, infos = active
    print(f"\nACTIVE_CHANNEL {channel.label} ({channel.pid:#06x})")
    cmd_info = pick(infos, CMD_USAGE_PAGE)
    in_info = pick(infos, IN_USAGE_PAGE)
    if not cmd_info or not in_info:
        print(f"MISSING_INTERFACE channel={channel.label} cmd={bool(cmd_info)} in={bool(in_info)}")
        if channel.wired:
            print(WIRED_FALLBACK_NOTE)
        return 2

    cmd = hid.device()
    inp = hid.device()
    try:
        cmd.open_path(cmd_info["path"])
        inp.open_path(in_info["path"])
        cmd.set_nonblocking(True)
        inp.set_nonblocking(True)

        print("\n--- model query ---")
        cmd.send_feature_report(MODEL_QUERY)
        drain(inp, "IN", 0.8, 8)
        drain(cmd, "CMD", 0.2, 64)

        print("\n--- battery status query ---")
        drain(inp, "IN(pre)", 0.1, 8)
        cmd.send_feature_report(STATUS_QUERY)
        frames = drain(inp, "IN", 3.0, 8)
        drain(cmd, "CMD", 0.3, 64)

        batteries = []
        for raw in frames:
            if len(raw) >= 4 and raw[0] == 0x06 and raw[1] == 0x56:
                batteries.append(raw)
        print("\n--- summary ---")
        if not batteries:
            if channel is WIRED_CHANNEL:
                print(f"NO_BATTERY_FRAME channel={channel.label} fallback={WIRED_FALLBACK_NOTE}")
                return 3
            print(f"NO_BATTERY_FRAME channel={channel.label} (mouse asleep / RF not connected / different firmware?)")
            return 3
        last = batteries[-1]
        pct = last[2] if last[2] <= 100 else None
        print(
            f"BATTERY_FRAME channel={channel.label} {last.hex(' ')} -> "
            f"percent={pct} charging={bool(last[3])}"
        )
        return 0 if pct is not None else 4
    except OSError as exc:
        print(f"OPEN_OR_IO_ERROR: {exc}")
        return 2
    finally:
        try:
            cmd.close()
        except Exception:
            pass
        try:
            inp.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
