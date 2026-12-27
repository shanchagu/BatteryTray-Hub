"""Read-only probe for Flydigi Space Station's local battery pipe.

Run from the tray-hub directory:
    .venv\\Scripts\\python.exe tools\\probe_flydigi_service.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tray_hub.battery.flydigi import (  # noqa: E402
    FlydigiServiceError,
    FlydigiServiceReader,
)


def main() -> int:
    reader = FlydigiServiceReader()
    try:
        devices = reader.connected_devices(timeout=3.0)
    except FlydigiServiceError as exc:
        print(f"unavailable: {exc}")
        return 1
    print(f"devices: {len(devices)}")
    for device in devices:
        print(
            f"  name={device.product_name!r} code={device.device_code!r} "
            f"uid={device.uid!r} category={device.category} "
            f"connect_type={device.connect_type} connected={device.is_connected} "
            f"level={device.battery_level} percent={device.battery_percent} "
            f"charging={device.charging} vidpid={device.vendor_id:04X}:{device.product_id:04X}"
        )
    return 0 if devices else 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
