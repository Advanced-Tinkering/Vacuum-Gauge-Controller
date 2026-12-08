"""V2.78 regression tests for Settings/modal responsiveness and freeze logs."""
from __future__ import annotations

import ast
from pathlib import Path
import tempfile
import time
import unittest

from ui_freeze_monitor import UiFreezeMonitor

ROOT = Path(__file__).resolve().parents[1]
MAIN = (ROOT / "main.py").read_text(encoding="utf-8")
COMBOS = (ROOT / "touch_widgets.py").read_text(encoding="utf-8")
KEYBOARD = (ROOT / "touch_keyboard.py").read_text(encoding="utf-8")


class FreezeDiagnosticTests(unittest.TestCase):
    def test_long_block_detected_and_stacks_written_once(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            log = Path(temp_dir) / "logs" / "ui_freeze.log"
            monitor = UiFreezeMonitor(log, timeout_s=3.0)
            monitor.heartbeat("Settings: Touch input")
            blocked_at = monitor._last_heartbeat + 4.0
            self.assertTrue(monitor.check_once(now=blocked_at))
            self.assertFalse(monitor.check_once(now=blocked_at + 1))
            body = log.read_text(encoding="utf-8")
            self.assertIn("Unresponsive Qt event loop", body)
            self.assertIn("Settings: Touch input", body)
            self.assertIn("End of thread stacks", body)
            monitor.heartbeat("None")
            self.assertTrue(monitor.check_once(now=monitor._last_heartbeat + 4))
            self.assertEqual(log.read_text(encoding="utf-8").count("Unresponsive Qt event loop"), 2)
            monitor.stop()

    def test_normal_heartbeats_do_not_write_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            log = Path(temp_dir) / "ui_freeze.log"
            monitor = UiFreezeMonitor(log, timeout_s=7.0)
            monitor.heartbeat("Measurement settings")
            self.assertFalse(monitor.check_once(now=monitor._last_heartbeat + 5.0))
            self.assertFalse(log.exists())
            monitor.stop()

    def test_invalid_timeout_rejected(self):
        with self.assertRaises(ValueError):
            UiFreezeMonitor(Path("not-created.log"), timeout_s=0)


class QtModalSourceContracts(unittest.TestCase):
    def test_all_sources_parse(self):
        for name in ("main.py", "touch_widgets.py", "touch_keyboard.py", "edwards_ui.py", "ui_freeze_monitor.py"):
            with self.subTest(name=name):
                ast.parse((ROOT / name).read_text(encoding="utf-8"))

    def test_touch_combos_open_without_nested_qt_event_loop(self):
        tree = ast.parse(COMBOS)
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "TouchComboBox")
        popup = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "showPopup")
        source = ast.get_source_segment(COMBOS, popup)
        self.assertNotIn("dialog.exec()", source)
        self.assertIn("self._touch_popup_dialog = dialog", source)
        self.assertIn("show_touch_dialog(parent, dialog)", source)
        self.assertNotIn("dialog.open()", source)

    def test_keypad_follows_settings_top_level_window(self):
        cls = next(n for n in ast.parse(KEYBOARD).body
                   if isinstance(n, ast.ClassDef) and n.name == "TouchNumberLineEdit")
        callback = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "open_keyboard")
        src = ast.get_source_segment(KEYBOARD, callback)
        self.assertIn("self.window()", src)
        self.assertIn("show_touch_dialog(self.window(), dialog)", src)
        self.assertNotIn("dialog.exec()", src)
        self.assertIn("def _keyboard_finished", KEYBOARD)

    def test_settings_child_dialogs_are_parented_to_settings(self):
        for phrase in ("DiagnosticsDialog(window, self).exec()", "RecordingsDialog(window, self).exec()"):
            self.assertIn(phrase, MAIN)
        self.assertIn("dialog_parent = QApplication.activeModalWidget() or self", MAIN)
        self.assertIn("EdwardsControlDialog(self, dialog_parent).exec()", MAIN)
        self.assertIn("PfeifferAdvancedDialog(self, dialog_parent).exec()", MAIN)

    def test_async_recording_errors_obey_current_modal(self):
        self.assertIn("def _show_recording_error(self, message", MAIN)
        self.assertIn("modal = QApplication.activeModalWidget()", MAIN)
        self.assertNotIn('lambda: QMessageBox.critical(self, "Recording error"', MAIN)

    def test_monitor_active_in_actual_main_loop(self):
        self.assertIn("ui_freeze_monitor.start()", MAIN)
        self.assertIn('LOG_DIR / "ui_freeze.log"', MAIN)
        self.assertIn("ui_health_timer.timeout.connect(ui_heartbeat)", MAIN)
        self.assertIn("APP_TITLE", MAIN)


if __name__ == "__main__":
    unittest.main()
