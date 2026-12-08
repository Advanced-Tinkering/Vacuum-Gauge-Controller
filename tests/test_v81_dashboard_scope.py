from __future__ import annotations

import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class V81DashboardScopeTests(unittest.TestCase):
    def load_profile(self, name: str):
        return json.loads((ROOT / "rs485_devices" / name).read_text(encoding="utf-8"))

    def test_edwards_normal_dashboard_is_compact(self):
        profile = self.load_profile("Edwards.json")
        params = profile["parameters"]
        dashboard = {int(p) for p, meta in params.items() if meta.get("dashboard")}
        self.assertEqual(profile["default_primary"], 902)
        self.assertEqual(profile["default_secondary"], [919, 909, 808])
        self.assertEqual(dashboard, {902, 919, 909, 808, 908, 809, 805})
        for service_parameter in (810, 811, 813, 913, 814, 914, 815, 915, 826):
            self.assertFalse(params[str(service_parameter)].get("dashboard"))
        editable = {
            int(p) for p, meta in params.items()
            if meta.get("control") and meta.get("dashboard_control")
        }
        self.assertEqual(editable, {805})

    def test_tc400_normal_dashboard_is_compact(self):
        profile = self.load_profile("TC400.json")
        params = profile["parameters"]
        dashboard = {int(p) for p, meta in params.items() if meta.get("dashboard")}
        self.assertEqual(profile["default_primary"], 398)
        self.assertEqual(profile["default_secondary"], [316, 310, 346])
        self.assertEqual(dashboard, {398, 316, 310, 313, 346, 326, 342, 707, 717})
        for advanced_parameter in (1, 4, 12, 25, 27, 30, 50, 311, 319, 700, 701, 719, 720, 721):
            self.assertFalse(params[str(advanced_parameter)].get("dashboard"))
        editable = {
            int(p) for p, meta in params.items()
            if meta.get("control") and meta.get("dashboard_control")
        }
        self.assertEqual(editable, {707, 717})

    def test_main_has_advanced_split_and_scope_filtering(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        for token in (
            'scope="dashboard"',
            'scope="alarm"',
            'normalize_rs485_dashboard_selection',
            'class PfeifferAdvancedDialog',
            'Open Pfeiffer Advanced',
            'Open Edwards Advanced',
            'dashboard_control',
        ):
            self.assertIn(token, source)


if __name__ == "__main__":
    unittest.main()
