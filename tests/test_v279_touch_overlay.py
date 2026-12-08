"""Regression tests for V2.79's touch dialogs embedded above Settings.

The live Qt tests require PySide6; they can be run headlessly with
``QT_QPA_PLATFORM=offscreen python -m unittest tests.test_v279_touch_overlay``.
"""
from __future__ import annotations

import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class EmbeddedModalContracts(unittest.TestCase):
    def test_source_parses(self):
        for filename in ("main.py", "touch_widgets.py", "touch_keyboard.py", "touch_modal_overlay.py"):
            with self.subTest(file=filename):
                ast.parse((ROOT / filename).read_text(encoding="utf-8"))

    def test_selector_not_a_native_modal_window(self):
        source = (ROOT / "touch_widgets.py").read_text(encoding="utf-8")
        self.assertIn("show_touch_dialog(parent, dialog)", source)
        self.assertNotIn("dialog.open()", source)
        self.assertNotIn("dialog.exec()", source)
        self.assertIn("dialog.finished.connect", source)
        self.assertIn("self._touch_popup_overlay", source)

    def test_numeric_keypad_not_a_native_modal_window(self):
        source = (ROOT / "touch_keyboard.py").read_text(encoding="utf-8")
        self.assertIn("show_touch_dialog(self.window(), dialog)", source)
        self.assertIn("dialog.finished.connect", source)
        self.assertIn("self.setText(dialog.value())", source)
        # Recording names can still use the native standalone text keyboard.
        self.assertIn("dialog.exec()", source)

    def test_overlay_stops_clicks_and_remains_child(self):
        source = (ROOT / "touch_modal_overlay.py").read_text(encoding="utf-8")
        for requirement in (
            "dialog.setParent(self, Qt.WindowType.Widget)",
            "self.setGeometry(parent.rect())",
            "self.raise_()",
            "event.accept()",
            "dialog.finished.connect(self._on_finished)",
            "parent.installEventFilter(self)",
            "self._host.removeEventFilter(self)",
        ):
            with self.subTest(requirement=requirement):
                self.assertIn(requirement, source)


try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QWidget
    from touch_keyboard import TouchNumberLineEdit
    from touch_widgets import TouchComboBox
    HAS_QT = True
except ImportError:
    HAS_QT = False


@unittest.skipUnless(HAS_QT, "PySide6 not installed in this environment")
class QtEmbeddedModalSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.host = QDialog()
        self.host.resize(900, 620)
        self.host.show()
        self.app.processEvents()

    def tearDown(self):
        self.host.close()
        self.app.processEvents()

    def test_selector_cannot_go_behind_settings_and_can_be_cancelled(self):
        combo = TouchComboBox(self.host)
        for text in ("BPG402-S", "CDG025D-S", "Other"):
            combo.addItem(text)
        combo.show()
        combo.showPopup()
        self.app.processEvents()
        overlay = combo._touch_popup_overlay
        dialog = combo._touch_popup_dialog
        self.assertIsNotNone(overlay)
        self.assertIsNotNone(dialog)
        self.assertIs(overlay.parentWidget(), self.host)
        self.assertIs(dialog.parentWidget(), overlay)
        self.assertFalse(dialog.isWindow(), "A native dialog can be hidden behind Settings")
        self.assertTrue(overlay.isVisible())
        self.assertTrue(dialog.isVisible())
        self.assertIs(self.host.childAt(2, 2), overlay)
        self.assertEqual(combo.currentIndex(), 0)
        dialog.reject()
        self.app.processEvents()
        self.assertIsNone(combo._touch_popup_dialog)
        self.assertEqual(combo.currentIndex(), 0)

    def test_selector_applies_option_then_allows_new_popup(self):
        combo = TouchComboBox(self.host)
        combo.addItems(["Air", "Ar", "N2"])
        combo.show()
        combo.showPopup()
        self.app.processEvents()
        buttons = combo._touch_popup_dialog.findChildren(QPushButton)
        selected = next(button for button in buttons if button.text() == "Ar")
        selected.click()
        self.app.processEvents()
        self.assertEqual(combo.currentText(), "Ar")
        self.assertIsNone(combo._touch_popup_overlay)
        combo.showPopup()
        self.app.processEvents()
        self.assertIsNotNone(combo._touch_popup_overlay)
        combo._touch_popup_dialog.reject()

    def test_numeric_keypad_is_embedded_and_writes_only_on_accept(self):
        edit = TouchNumberLineEdit("1e-3", self.host)
        edit.show()
        edit.open_keyboard()
        self.app.processEvents()
        dialog = edit._keyboard_dialog
        overlay = edit._keyboard_overlay
        self.assertIsNotNone(dialog)
        self.assertIs(dialog.parentWidget(), overlay)
        self.assertFalse(dialog.isWindow())
        dialog.entry.setText("2.5e-4")
        dialog.reject()
        self.assertEqual(edit.text(), "1e-3")
        edit.open_keyboard()
        dialog = edit._keyboard_dialog
        dialog.entry.setText("2.5e-4")
        dialog.accept()
        self.assertEqual(edit.text(), "2.5e-4")
