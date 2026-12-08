from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "main.py").read_text(encoding="utf-8")


class RecordingFlowTests(unittest.TestCase):
    def test_re_is_imported(self) -> None:
        tree = ast.parse(SOURCE)
        imported = set()
        for node in tree.body:
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
        self.assertIn("re", imported)

    def test_recording_flow_uses_name_dialog_and_internal_folder(self) -> None:
        tree = ast.parse(SOURCE)
        controller = next(node for node in tree.body
                          if isinstance(node, ast.ClassDef) and node.name == "GaugeController")
        method = next(node for node in controller.body
                      if isinstance(node, ast.FunctionDef) and node.name == "toggle_recording")
        source = ast.get_source_segment(SOURCE, method)
        self.assertIn("TouchKeyboardDialog.get_text", source)
        self.assertIn("RECORDINGS_DIR", source)
        self.assertIn("sanitize_recording_name", source)


if __name__ == "__main__":
    unittest.main()
