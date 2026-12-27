"""Optional external bridge provider loader contract."""

import tempfile
import unittest
from pathlib import Path

from tray_hub.battery.bridge import load_external_bridges
from tray_hub.battery.provider import default_battery_sources

GOOD_MODULE = """
from tray_hub.battery.models import BatteryTransport

class DemoBridge:
    id = "demo-bridge"
    transport = BatteryTransport.Dongle24G
    def poll(self, now, *, force=False):
        return []
    def topology_signature(self):
        return (("demo",),)
    def next_due(self, now):
        return None
    def close(self):
        pass

def create_provider():
    return DemoBridge()
"""

BAD_MODULE = """
def create_provider():
    raise RuntimeError("simulated bridge failure")
"""

NO_FACTORY_MODULE = "VALUE = 1\n"


class BridgeLoaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_good_bridge_loads_and_bad_files_are_isolated(self):
        (self.root / "good.py").write_text(GOOD_MODULE, encoding="utf-8")
        (self.root / "bad.py").write_text(BAD_MODULE, encoding="utf-8")
        (self.root / "nofactory.py").write_text(NO_FACTORY_MODULE, encoding="utf-8")
        sources = load_external_bridges(self.root)
        self.assertEqual([source.id for source in sources], ["demo-bridge"])
        self.assertEqual(sources[0].transport.value, "dongle_24g")

    def test_bridge_registers_next_to_hid_source(self):
        (self.root / "good.py").write_text(GOOD_MODULE, encoding="utf-8")
        sources = default_battery_sources(enable_ble=False, bridge_dir=self.root)
        self.assertEqual(
            [source.id for source in sources][:3],
            ["bluetooth-hfp", "hid-24g", "demo-bridge"],
        )

    def test_missing_bridge_directory_is_empty(self):
        self.assertEqual(load_external_bridges(self.root / "missing"), [])


if __name__ == "__main__":
    unittest.main()
