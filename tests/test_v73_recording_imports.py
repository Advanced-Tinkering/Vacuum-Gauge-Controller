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
        self.assertIn("QInputDialog.getText", SOURCE)
        self.assertIn("RECORDINGS_DIR", SOURCE)
        self.assertIn("sanitize_recording_name", SOURCE)


if __name__ == "__main__":
    unittest.main()
