"""Regression checks for the smoothing control placement and persistence."""
from __future__ import annotations

import unittest
from pathlib import Path

from config_io import migrate_config, validate_config

SOURCE = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")


class SmoothingUiRegressionTests(unittest.TestCase):
    def test_filter_widget_created_as_measurement_row_not_graph_row(self):
        self.assertIn("measurement_form.addRow(self.analog_filter_label, self.analog_filter_combo)", SOURCE)
        self.assertNotIn("graph_form.addRow(self.analog_filter_label, self.analog_filter_combo)", SOURCE)

    def test_graph_visibility_does_not_control_analog_widget(self):
        section = SOURCE.split("    def update_dynamic_ui(self) -> None:", 1)[1].split("    def ", 1)[0]
        self.assertIn("self.analog_filter_combo.setVisible(analog_visible)", section)
        self.assertIn('self.source_combo.currentData() == "analog"', section)
        analog_lines = section.split("analog_visible =", 1)[1].split("self._set_rows_visible", 1)[0]
        self.assertNotIn("self.view_combo", analog_lines)
        self.assertNotIn("graph_active", analog_lines)

    def test_saved_filter_preserved_for_analog_modes(self):
        for tau in (0, 0.5, 1, 2, 5):
            conf = migrate_config({"channels": [{"measurement_source": "analog", "analog_filter_seconds": tau}]})
            validate_config(conf)
            self.assertEqual(conf["channels"][0]["analog_filter_seconds"], tau)


if __name__ == "__main__":
    unittest.main()
