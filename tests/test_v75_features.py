from __future__ import annotations

import ast
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "main.py").read_text(encoding="utf-8")


class V75FeatureTests(unittest.TestCase):
    def test_psg_family_profile_name_and_models(self) -> None:
        path = ROOT / "sensors" / "PSG50X_PSG51X.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(document["name"], "PSG50X / PSG51X")
        self.assertEqual(
            document["profile"]["models"],
            ["PSG500", "PSG500-S", "PSG502-S", "PSG510-S", "PSG512-S"],
        )
        self.assertIn("PSG500", document["profile"]["aliases"])

    def test_live_graph_ui_has_no_full_history_choice(self) -> None:
        tree = ast.parse(SOURCE)
        widget = next(
            n for n in tree.body
            if isinstance(n, ast.ClassDef) and n.name == "ChannelSettingsWidget"
        )
        init = next(
            n for n in widget.body
            if isinstance(n, ast.FunctionDef) and n.name == "__init__"
        )
        method_source = ast.get_source_segment(SOURCE, init) or ""
        self.assertNotIn("All retained history", method_source)
        self.assertIn("Last 1 hour", method_source)

    def test_old_full_history_config_migrates_to_one_hour(self) -> None:
        self.assertIn('if self.graph_time_mode == "full"', SOURCE)
        self.assertIn('self.graph_time_mode = "3600"', SOURCE)

    def test_graph_performance_hooks_exist(self) -> None:
        self.assertIn("setClipToView(True)", SOURCE)
        self.assertIn('setDownsampling(auto=True, method="peak")', SOURCE)
        self.assertIn("QApplication.activeModalWidget()", SOURCE)
        self.assertIn("reversed(s.times)", SOURCE)

    def test_log_graph_is_visibly_marked(self) -> None:
        self.assertIn('QLabel("LOG SCALE")', SOURCE)
        self.assertIn('· logarithmic', SOURCE)
        self.assertIn('alpha=0.28 if use_log else 0.18', SOURCE)

    def test_recording_duplicate_warning_exists(self) -> None:
        self.assertIn("Recording name already exists", SOURCE)
        self.assertIn("Create another recording with this name?", SOURCE)

    def test_recordings_selection_style_exists(self) -> None:
        self.assertIn("#recordingsTable::item:selected", SOURCE)
        self.assertIn("selection-background-color", SOURCE)

    def test_channel_status_dashboard_uses_tiles(self) -> None:
        self.assertIn('setObjectName("statusTile")', SOURCE)
        self.assertIn('"CURRENT VALUE"', SOURCE)
        self.assertIn('QGridLayout()', SOURCE)


if __name__ == "__main__":
    unittest.main()
