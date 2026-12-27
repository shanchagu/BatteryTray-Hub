"""One-shot diagnostic probe for the Compx 3554:FA09 2.4G keyboard receiver.

Prints every HID collection of the receiver, the FF02:0002 report descriptor
summary, then sends the same read-only BY battery query the tray app uses and
prints every frame it receives.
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
    CMD_USAGE_PAGE,
    USAGE,
    VID,
    RECEIVER_PID,
    build_query,
    parse_reply,
    supports_by_layout,
)


def main() -> int:
    infos = list(hid.enumerate(VID, RECEIVER_PID))
    print(f"=== hid.enumerate({VID:#06x}, {RECEIVER_PID:#06x}) -> {len(infos)} collections ===")
    for i in sorted(infos, key=lambda d: (d.get("interface_number", 0), d.get("usage_page", 0))):
        print(
            f"  usage_page={i.get('usage_page', 0):#06x} usage={i.get('usage', 0):#06x} "
            f"iface={i.get('interface_number')} product={i.get('product_string')!r} "
            f"manufacturer={i.get('manufacturer_string')!r}"
        )
    info = next(
        (i for i in infos if i.get("usage_page") == CMD_USAGE_PAGE and i.get("usage") == USAGE),
        None,
    )
    if info is None:
        print("FF02:0002 collection not found")
        return 2
    dev = hid.device()
    try:
        dev.open_path(info["path"])
        descriptor = bytes(dev.get_report_descriptor())
        print(f"\nFF02 descriptor layout ok: {supports_by_layout(descriptor)} ({len(descriptor)} bytes)")
        dev.set_nonblocking(True)
        while dev.read(64):
            pass
        query = build_query()
        print(f"send: {query.hex(' ')}")
        print(f"write returned: {dev.write(query)}")
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            raw = dev.read(64)
            if raw:
                data = bytes(raw)
                reading = parse_reply(data)
                print(f"read: {data.hex(' ')} -> {reading}")
                if reading is not None and reading.percent is not None:
                    print(f"BATTERY percent={reading.percent}")
                    return 0
            else:
                time.sleep(0.01)
        print("NO_REPLY (keyboard asleep or firmware ignores the 4A query)")
        return 3
    except OSError as exc:
        print(f"OPEN_OR_IO_ERROR: {exc}")
        return 2
    finally:
        try:
            dev.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
