from __future__ import annotations

import ast
import json
import math
from pathlib import Path
import threading
import time
from typing import Any
import unittest

from edwards_protocol import (
    EdwardsSerial,
    decode_query,
    fault_text,
    parameter_query,
    supported_pump_identity,
)

ROOT = Path(__file__).resolve().parents[1]


class V80RS485ControlTests(unittest.TestCase):
    def pfeiffer_class(self):
        """Load the pure transport class without importing Qt/main dependencies."""
        tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
        node = next(
            item for item in tree.body
            if isinstance(item, ast.ClassDef)
            and item.name == "PfeifferVacuumRS485Port"
        )
        module = ast.Module(body=[node], type_ignores=[])
        ast.fix_missing_locations(module)
        namespace = {
            "Any": Any,
            "math": math,
            "threading": threading,
            "time": time,
        }
        exec(compile(module, "<PfeifferVacuumRS485Port>", "exec"), namespace)
        return namespace["PfeifferVacuumRS485Port"]

    def test_edwards_identity_is_allowlisted_not_prefix_matched(self):
        self.assertTrue(supported_pump_identity("nXDS15i"))
        self.assertTrue(supported_pump_identity("nXR60i"))
        self.assertTrue(supported_pump_identity("nXL110iD Enhanced"))
        self.assertFalse(supported_pump_identity("nXDS999i"))
        self.assertFalse(supported_pump_identity("nXRfuture"))

    def test_edwards_documented_ranges_are_checked(self):
        self.assertEqual(decode_query("V809", "5000;-300;15000"), [5000, -300, 15000])
        for obj, data in (
            ("V802", "256;0000;0000;0000;0000"),
            ("V808", "151;20"),
            ("V809", "5001;0;0"),
            ("S805", "65"),
        ):
            with self.assertRaises(ValueError):
                decode_query(obj, data)

    def test_edwards_dashboard_settings_are_readable(self):
        driver = EdwardsSerial(None, simulation=True)
        values = {
            p: (ok, value)
            for p, ok, value, _ in driver.read_parameters(0, [804, 805, 806, 825])
        }
        self.assertEqual(values[804], (True, 80))
        self.assertEqual(values[805], (True, 70))
        driver.write(0, "S805", 88)
        self.assertEqual(driver.query(0, "S805"), [88])
        self.assertEqual(parameter_query(919), "V809")
        self.assertIn("Serial-enable interlock", fault_text(8192))

    def test_pfeiffer_control_frame_matches_manual_example(self):
        port = self.pfeiffer_class()
        self.assertEqual(
            port.control_frame(42, 10, True, 0),
            b"0421001006111111020\r",
        )

    def test_pfeiffer_simulation_accepts_documented_setpoint(self):
        port_cls = self.pfeiffer_class()
        port = port_cls("fake", simulation=True)
        self.assertEqual(
            port.write_parameter(1, 707, 2, 72.5),
            "Device acknowledged command",
        )
        self.assertEqual(port.read_parameter(1, 707, 2), (True, 72.5))
        port.write_parameter(1, 2, 0, True)
        self.assertEqual(port.read_parameter(1, 2, 0), (True, True))

    def test_profiles_expose_controls_but_hide_critical_configuration(self):
        edwards = json.loads((ROOT / "rs485_devices" / "Edwards.json").read_text())
        tc400 = json.loads((ROOT / "rs485_devices" / "TC400.json").read_text())
        self.assertIn("control", edwards["parameters"]["805"])
        self.assertIn("control", tc400["parameters"]["707"])
        self.assertIn("control", tc400["parameters"]["10"])
        self.assertNotIn("777", tc400["parameters"])
        self.assertNotIn("797", tc400["parameters"])

    def test_main_contains_device_aware_dashboard_controls(self):
        source = (ROOT / "main.py").read_text(encoding="utf-8")
        for token in (
            "pump_start_stop_button",
            "pump_mode_button",
            "edit_rs485_parameter",
            "toggle_rs485_pump",
            "toggle_rs485_standby",
            "acknowledge_rs485_error",
            "show_rs485_controls",
        ):
            self.assertIn(token, source)


if __name__ == "__main__":
    unittest.main()
