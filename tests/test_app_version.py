"""Ensure the GUI, logs and recording metadata use the same release identity."""
import ast
from pathlib import Path
import unittest
from app_version import APP_TITLE, SOFTWARE_VERSION


class TestAppVersion(unittest.TestCase):
    def test_release_identity(self):
        self.assertRegex(SOFTWARE_VERSION, r"^\d+\.\d+$")
        self.assertEqual(APP_TITLE, f"Gauge Controller V{SOFTWARE_VERSION}")

    def test_runtime_uses_shared_identity(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / "main.py").read_text())
        for method in ("setWindowTitle", "setApplicationName"):
            self.assertTrue(any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                                and n.func.attr == method and any(isinstance(a, ast.Name) and a.id == "APP_TITLE" for a in n.args)
                                for n in ast.walk(tree)), method)
        values = [v for n in ast.walk(tree) if isinstance(n, ast.Dict) for k, v in zip(n.keys, n.values)
                  if isinstance(k, ast.Constant) and k.value == "software_version"]
        self.assertTrue(values)
        self.assertTrue(all(isinstance(v, ast.Name) and v.id == "SOFTWARE_VERSION" for v in values))
        self.assertTrue(any(isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                            and n.func.attr == "info" and any(isinstance(a, ast.Name) and a.id == "APP_TITLE" for a in n.args)
                            for n in ast.walk(tree)))
