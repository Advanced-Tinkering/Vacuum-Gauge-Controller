"""Regression checks for the V2.74 Power menu, without importing Qt."""

import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "main.py").read_text(encoding="utf-8")


def _method_source(name):
    module = ast.parse(SOURCE)
    controller = next(
        node for node in module.body
        if isinstance(node, ast.ClassDef) and node.name == "GaugeController"
    )
    method = next(
        node for node in controller.body
        if isinstance(node, ast.FunctionDef) and node.name == name
    )
    return ast.get_source_segment(SOURCE, method)


class PowerMenuTests(unittest.TestCase):
    def test_visual_hierarchy_and_order(self):
        code = _method_source("show_power_menu")
        buttons = [
            (node.value.args[0].value, node.targets[0].id)
            for node in ast.walk(ast.parse(code))
            if isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == "QPushButton"
            and node.value.args
            and isinstance(node.value.args[0], ast.Constant)
        ]
        # ast.walk follows the method statement order for this flat layout.
        self.assertEqual(buttons, [
            ("Shutdown", "shutdown"),
            ("Restart", "restart"),
            ("Cancel", "cancel"),
            ("Exit to Desktop", "desktop"),
        ])
        self.assertIn("layout.addWidget(shutdown)", code)
        self.assertIn("layout.addLayout(secondary)", code)
        self.assertLess(code.index("layout.addLayout(secondary)"), code.index("layout.addWidget(desktop)"))
        self.assertIn("shutdown.setMinimumHeight(int(round(68 * self.ui_scale)))", code)
        self.assertIn("restart.setMinimumHeight(int(round(42 * self.ui_scale)))", code)
        self.assertIn("desktop.setMinimumHeight(int(round(38 * self.ui_scale)))", code)

    def test_cancel_desktop_and_power_paths_unchanged(self):
        code = _method_source("show_power_menu")
        self.assertIn("cancel.clicked.connect(dialog.reject)", code)
        self.assertIn("cancel.setDefault(True)", code)
        self.assertIn("self.exit_to_desktop()", code)
        self.assertIn("if action not in (shutdown_action, restart_action):", code)
        self.assertIn("self._running_on_raspberry_pi()", code)
        self.assertIn('command = "poweroff" if action == shutdown_action else "reboot"', code)
        self.assertIn('subprocess.Popen(["systemctl", command]', code)
        self.assertIn("self.close()", _method_source("exit_to_desktop"))

    def test_dark_and_light_styles_and_version(self):
        self.assertIn("QPushButton#powerShutdownButton", SOURCE)
        self.assertIn("QPushButton#powerSecondaryButton", SOURCE)
        self.assertIn("QPushButton#powerDesktopButton", SOURCE)
        self.assertIn("accent_luminance", SOURCE)
        self.assertIn("color: {power_action_text}", SOURCE)
        self.assertIn('"software_version": SOFTWARE_VERSION', SOURCE)
        self.assertIn("APP_TITLE", SOURCE)


if __name__ == '__main__':
    unittest.main()
