"""External JSON profile contract and per-rule fault isolation."""

import json
import tempfile
import unittest
from pathlib import Path

from tray_hub.battery.profiles import (
    ProfileError,
    ProfileStore,
    parse_profile,
)

MINIMAL = {
    "id": "my-2g-mouse",
    "name": "我的 2.4G 鼠标",
    "kind": "mouse",
    "vid": "0x1234",
    "pid": "0x5678",
    "usagePage": "0xFF00",
    "usage": "0x0001",
    "reportId": 0,
    "reportType": "input",
    "offset": 2,
    "mask": 255,
    "scale": 1,
    "min": 0,
    "max": 100,
}


def entry(usage_page=0xFF00, usage=1):
    return {"usage_page": usage_page, "usage": usage}


class ParseTests(unittest.TestCase):
    def test_minimal_template_parses_without_vendor_knowledge(self):
        profile = parse_profile(MINIMAL, fallback_id="ignored", source="test.json")
        self.assertEqual(profile.id, "my-2g-mouse")
        self.assertEqual(profile.vid, 0x1234)
        self.assertEqual(profile.pid, 0x5678)
        self.assertEqual(profile.usage_page, 0xFF00)
        self.assertEqual(profile.usage, 1)
        self.assertEqual(profile.offset, 2)
        self.assertEqual(profile.mask, 0xFF)
        self.assertEqual(profile.scale, 1)
        self.assertEqual((profile.minimum, profile.maximum), (0, 100))
        self.assertTrue(profile.matches(0x1234, 0x5678, (entry(),)))
        self.assertFalse(profile.matches(0x1234, 0x5679, (entry(),)))
        self.assertFalse(profile.matches(0x1234, 0x5678, (entry(0xFF00, 2),)))

    def test_query_and_signature_are_declarative_fields(self):
        data = dict(MINIMAL)
        data.update(
            {
                "reportId": 0x13,
                "reportType": "input",
                "signature": "06 56",
                "query": {
                    "reportType": "feature",
                    "reportId": 0,
                    "data": "AA BB CC",
                },
            }
        )
        profile = parse_profile(data, fallback_id="ignored")
        self.assertEqual(profile.signature, b"\x06\x56")
        self.assertEqual(profile.report_id, 0x13)
        self.assertEqual(profile.query.report_type, "feature")
        self.assertEqual(profile.query.usage_page, 0xFF00)
        self.assertEqual(profile.query.data, b"\xAA\xBB\xCC")

    def test_missing_or_invalid_fields_are_rejected(self):
        cases = []
        for missing in ("vid", "pid", "usagePage", "usage", "reportId", "reportType", "offset", "mask", "scale"):
            data = dict(MINIMAL)
            data.pop(missing)
            cases.append((f"missing {missing}", data))
        for name, value in (
            ("offset", -1),
            ("mask", 0),
            ("scale", 0),
            ("scale", -2),
            ("reportId", 256),
            ("min", 120),
            ("max", 101),
            ("reportType", "output"),
            ("kind", "printer"),
        ):
            data = dict(MINIMAL)
            data[name] = value
            cases.append((f"invalid {name}={value}", data))
        data = dict(MINIMAL)
        data["min"] = 80
        data["max"] = 20
        cases.append(("min > max", data))
        for label, data in cases:
            with self.subTest(label=label):
                with self.assertRaises(ProfileError):
                    parse_profile(data, fallback_id="test")

    def test_usage_values_can_be_decimal_or_hex(self):
        data = dict(MINIMAL)
        data.update({"vid": 0x1234, "pid": 22136, "usagePage": "65280", "usage": "0x1"})
        profile = parse_profile(data, fallback_id="test")
        self.assertEqual(profile.vid, 0x1234)
        self.assertEqual(profile.pid, 0x5678)
        self.assertEqual(profile.usage_page, 0xFF00)

    def test_transport_metadata_is_optional_and_validated(self):
        self.assertEqual(parse_profile(MINIMAL, fallback_id="test").transport, "")
        explicit = parse_profile(
            dict(MINIMAL, transport="2.4G"),
            fallback_id="test",
        )
        self.assertEqual(explicit.transport, "2.4g")
        self.assertEqual(
            parse_profile(dict(MINIMAL, transport="usb"), fallback_id="test").transport,
            "wired",
        )
        self.assertEqual(
            parse_profile(
                dict(MINIMAL, transport="bluetooth"),
                fallback_id="test",
            ).transport,
            "bluetooth",
        )
        with self.assertRaises(ProfileError):
            parse_profile(dict(MINIMAL, transport="serial"), fallback_id="test")


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def write(self, name, value):
        (self.root / name).write_text(json.dumps(value), encoding="utf-8")

    def test_one_bad_file_does_not_block_other_profiles(self):
        self.write("good.json", MINIMAL)
        (self.root / "broken.json").write_text("{not json", encoding="utf-8")
        store = ProfileStore(self.root)
        profiles = store.load()
        self.assertEqual([profile.id for profile in profiles], ["my-2g-mouse"])
        self.assertIn("broken.json", store.errors)
        self.assertNotIn("good.json", store.errors)

    def test_rule_array_isolates_only_the_invalid_entry(self):
        second = dict(MINIMAL, id="second-profile", vid="0xAAAA", pid="0xBBBB")
        invalid = dict(MINIMAL, id="bad-profile", offset=-1)
        self.write("pack.json", [second, invalid])
        store = ProfileStore(self.root)
        profiles = store.load()
        self.assertEqual([profile.id for profile in profiles], ["second-profile"])
        self.assertIn("pack.json#1", store.errors)

    def test_duplicate_ids_are_isolated(self):
        self.write("a.json", MINIMAL)
        self.write("b.json", MINIMAL)
        store = ProfileStore(self.root)
        profiles = store.load()
        self.assertEqual(len(profiles), 1)
        self.assertIn("b.json", store.errors)

    def test_manual_reload_adds_new_profile(self):
        store = ProfileStore(self.root)
        self.assertEqual(store.load(), ())
        self.write("new.json", MINIMAL)
        self.assertEqual(len(store.load()), 1)

    def test_find_matches_the_same_child_interface(self):
        self.write("mouse.json", MINIMAL)
        store = ProfileStore(self.root)
        store.load()
        children = (
            {
                "vendor_id": 0xAAAA,
                "product_id": 0x0001,
                "usage_page": 0xFF00,
                "usage": 1,
            },
            {
                "vendor_id": 0x1234,
                "product_id": 0x5678,
                "usage_page": 0xFF00,
                "usage": 1,
            },
        )
        self.assertEqual(store.find(0xAAAA, 0x0001, children).id, "my-2g-mouse")

        # The right UsagePage on one child plus the right VID/PID on another
        # child is not a match: both must belong to the same interface.
        split = (
            {
                "vendor_id": 0x1234,
                "product_id": 0x5678,
                "usage_page": 0xFF00,
                "usage": 2,
            },
            {
                "vendor_id": 0xAAAA,
                "product_id": 0x0001,
                "usage_page": 0xFF00,
                "usage": 1,
            },
        )
        self.assertIsNone(store.find(0xAAAA, 0x0001, split))

    def test_missing_directory_is_an_empty_store(self):
        store = ProfileStore(self.root / "missing")
        self.assertEqual(store.load(), ())
        self.assertEqual(store.errors, {})


if __name__ == "__main__":
    unittest.main()
