"""Read-only diagnostic for the unified HFP / 2.4G / optional BLE layer.

Run from the tray-hub directory:
    .venv\\Scripts\\python.exe tools\\probe_unified_battery.py
"""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tray_hub.battery import default_battery_sources  # noqa: E402
from tray_hub.battery.aggregator import BatteryAggregator  # noqa: E402


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    aggregator = BatteryAggregator(default_battery_sources())
    try:
        aggregator.request_refresh()
        for record in aggregator.poll(time.time()):
            stamp = (
                record.last_updated_utc.isoformat()
                if record.last_updated_utc
                else "-"
            )
            print(
                f"{record.device_key} name={record.display_name!r} "
                f"transport={record.transport.value} percent={record.battery_percent} "
                f"state={record.connection_state.value} reason={record.status_reason.value} "
                f"confidence={record.confidence.value} "
                f"updated={stamp} note={record.note!r}"
            )
            print(
                f"  primary={record.primary_node_id or '-'} "
                f"source={record.source_node_id or '-'} "
                f"session={record.session_key or '-'} "
                f"adapter={record.adapter_id or '-'}"
            )
    finally:
        aggregator.close()
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
