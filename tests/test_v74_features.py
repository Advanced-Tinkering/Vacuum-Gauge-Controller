from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path

from graph_utils import graph_window_seconds
from recording_helpers import (
    export_recording,
    human_size,
    load_semicolon_csv,
    sanitize_recording_name,
    unique_path,
)
from remote_protocol import build_remote_snapshot

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "main.py").read_text(encoding="utf-8")


class V74FeatureTests(unittest.TestCase):
    def test_graph_windows(self) -> None:
        self.assertEqual(graph_window_seconds("30"), 30.0)
        self.assertEqual(graph_window_seconds("1800"), 1800.0)
        self.assertEqual(graph_window_seconds("3600"), 3600.0)
        self.assertIsNone(graph_window_seconds("full"))
        self.assertEqual(graph_window_seconds("rolling_30"), 30.0)

    def test_recording_name_cleanup(self) -> None:
        self.assertEqual(
            sanitize_recording_name("Vacuum test #1"),
            "Vacuum_test_1",
        )

    def test_recording_export_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "measurement.csv"
            source.write_text("A;B\n1;2\n", encoding="utf-8")
            destination = root / "usb"
            destination.mkdir()
            copied = export_recording(source, destination)
            self.assertEqual(copied.read_text(), source.read_text())

    def test_semicolon_csv_loader(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.csv"
            path.write_text("A;B\n1;2\n", encoding="utf-8")
            header, rows = load_semicolon_csv(path)
            self.assertEqual(header, ["A", "B"])
            self.assertEqual(rows, [["1", "2"]])

    def test_human_size(self) -> None:
        self.assertEqual(human_size(1024), "1.0 KB")

    def test_unique_recording_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "recording.csv"
            path.write_text("x", encoding="utf-8")
            self.assertEqual(unique_path(path).name, "recording_2.csv")

    def test_remote_snapshot_is_json_safe_shape(self) -> None:
        snapshot = build_remote_snapshot(
            channels=[{"channel": 1, "value": 1.0}],
            temperature_c=42.0,
            fan_on=True,
            recording=False,
            recording_elapsed_s=0.0,
        )
        self.assertEqual(snapshot["protocol_version"], 1)
        self.assertTrue(snapshot["fan_on"])

    def test_only_three_active_gauge_profiles_ship(self) -> None:
        active = sorted(
            path.name
            for path in (ROOT / "sensors").glob("*.json")
            if path.name != "gauge_identification_reference.json"
        )
        self.assertEqual(
            active,
            ["BPG402-S.json", "PCR260.json", "PSG50X_PSG51X.json"],
        )

    def test_settings_have_only_three_top_level_tabs(self) -> None:
        tree = ast.parse(SOURCE)
        settings = next(
            node for node in tree.body
            if isinstance(node, ast.ClassDef)
            and node.name == "SettingsDialog"
        )
        init = next(
            node for node in settings.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "__init__"
        )
        method_source = ast.get_source_segment(SOURCE, init) or ""
        self.assertIn('"General"', method_source)
        self.assertIn('"Channel 1"', method_source)
        self.assertIn('"Channel 2"', method_source)
        self.assertNotIn('self.tabs.addTab(self._scroll_page(alarm_page)', method_source)
        self.assertNotIn('self.tabs.addTab(self._scroll_page(cooling_page)', method_source)
        self.assertIn('CollapsibleSection("Alarm outputs"', method_source)
        self.assertIn('CollapsibleSection("Temperature / Cooling"', method_source)

    def test_recording_uses_internal_folder_not_save_dialog(self) -> None:
        tree = ast.parse(SOURCE)
        controller = next(
            node for node in tree.body
            if isinstance(node, ast.ClassDef)
            and node.name == "GaugeController"
        )
        method = next(
            node for node in controller.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "toggle_recording"
        )
        method_source = ast.get_source_segment(SOURCE, method) or ""
        self.assertIn("RECORDINGS_DIR", method_source)
        self.assertNotIn("QFileDialog", method_source)

    def test_log_graph_and_interactive_status_exist(self) -> None:
        self.assertIn('"Logarithmic", "log"', SOURCE)
        self.assertIn("graph_window_seconds", SOURCE)
        self.assertIn("def show_channel_status", SOURCE)
        self.assertIn("class RecordingsDialog", SOURCE)
        self.assertIn("class RecordingViewerDialog", SOURCE)


if __name__ == "__main__":
    unittest.main()
