"""Read-only probe for Windows' cached Bluetooth headset battery.

Run from the tray-hub directory:
    .venv\\Scripts\\python.exe tools\\probe_bluetooth_battery.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from providers.headset import HeadsetProvider, WindowsBluetoothReader  # noqa: E402


def main() -> int:
    reader = WindowsBluetoothReader()
    print("paired Classic Bluetooth devices:")
    for device in reader.bluetooth_devices():
        print(
            f"  {device.address} connected={device.connected} name={device.name!r}"
        )

    print("HFP battery nodes:")
    for node in reader.battery_nodes():
        print(f"  {node.address} percent={node.percent} name={node.name!r}")

    print("provider topology:", reader.signature())
    for item in HeadsetProvider(reader).poll(0.0):
        print(
            f"  id={item.id} name={item.name!r} percent={item.percent} "
            f"present={item.present} transport={item.transport!r} note={item.note!r}"
        )
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
