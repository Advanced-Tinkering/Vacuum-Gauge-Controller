"""Geometry and presentation regression tests for V2.80 touch pickers."""
from __future__ import annotations

import ast
from pathlib import Path
import unittest

from touch_selection_geometry import (
    OPTION_HEIGHT,
    OPTION_SPACING,
    GRID_PADDING,
    GRID_BORDER,
    plan_selection_geometry,
)

ROOT = Path(__file__).resolve().parents[1]


class TouchPickerGeometryTests(unittest.TestCase):
    def test_picker_fits_host_and_rows_never_compress(self):
        for width, height in [(760, 420), (800, 480), (560, 350), (360, 260), (320, 220)]:
            for count in (1, 2, 3, 8, 15, 30, 60):
                with self.subTest(width=width, height=height, count=count):
                    plan = plan_selection_geometry(count, width, height)
                    self.assertLessEqual(plan.panel_width, width)
                    self.assertLessEqual(plan.panel_height, height)
                    self.assertGreaterEqual(plan.columns * plan.rows, count)
                    expected_height = (2 * (GRID_PADDING + GRID_BORDER)
                                       + plan.rows * OPTION_HEIGHT
                                       + (plan.rows - 1) * OPTION_SPACING)
                    self.assertEqual(plan.content_height, expected_height)
                    self.assertEqual(plan.scroll_needed, plan.content_height > plan.viewport_height)

    def test_small_screen_uses_scrolling_instead_of_row_clipping(self):
        plan = plan_selection_geometry(30, 320, 220)
        self.assertEqual(plan.columns, 1)
        self.assertTrue(plan.scroll_needed)
        self.assertGreater(plan.content_height, plan.viewport_height)

    def test_medium_screen_uses_multiple_columns_and_scrolls_without_shrinking(self):
        plan = plan_selection_geometry(15, 760, 420)
        self.assertGreater(plan.columns, 1)
        # Preserving full-size touch targets takes priority over showing all
        # rows at once; overflow must remain scrollable.
        self.assertTrue(plan.scroll_needed)

    def test_empty_list_and_impossibly_small_host_rejected(self):
        with self.assertRaises(ValueError):
            plan_selection_geometry(0, 700, 430)
        with self.assertRaises(ValueError):
            plan_selection_geometry(2, 70, 430)


class TouchPickerAppearanceContracts(unittest.TestCase):
    def test_code_is_valid_python(self):
        for filename in ('main.py', 'touch_widgets.py', 'touch_keyboard.py',
                         'touch_modal_overlay.py', 'touch_selection_geometry.py'):
            with self.subTest(filename=filename):
                ast.parse((ROOT / filename).read_text(encoding='utf-8'))

    def test_explicit_border_and_no_extra_button_vertical_padding(self):
        source = (ROOT / 'main.py').read_text(encoding='utf-8')
        self.assertIn('QDialog#touchSelectionDialog {{', source)
        self.assertIn('border: 2px solid {strong_border};', source)
        self.assertIn('border-radius: 15px;', source)
        self.assertIn('QWidget#touchSelectionOptions {{', source)
        self.assertIn('min-height: 0px;', source)
        self.assertIn('padding: 0px 14px;', source)
        self.assertIn('APP_TITLE', source)

    def test_dialog_uses_scroll_and_fixed_height_buttons(self):
        source = (ROOT / 'touch_widgets.py').read_text(encoding='utf-8')
        self.assertIn('setFixedHeight(self._OPTION_HEIGHT)', source)
        self.assertIn('plan_selection_geometry(', source)
        self.assertIn('options_widget.setFixedHeight(geometry.content_height)', source)
        self.assertIn('QScrollArea(dialog)', source)
        self.assertIn('show_touch_dialog(parent, dialog)', source)
        self.assertNotIn('dialog.exec()', source)

    def test_embedded_numeric_keyboard_gets_bounded_size_and_border(self):
        source = (ROOT / 'touch_keyboard.py').read_text(encoding='utf-8')
        self.assertIn('if mode == "number" and parent is not None:', source)
        self.assertIn('border: 2px solid #647282;', source)


try:
    from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QScrollArea
    from touch_widgets import TouchComboBox
    HAS_QT = True
except ImportError:
    HAS_QT = False


@unittest.skipUnless(HAS_QT, 'PySide6 unavailable; run on the Raspberry Pi')
class QtTouchPickerLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_no_button_overlap_and_card_stays_in_settings(self):
        host = QDialog()
        host.resize(780, 450)
        host.show()
        combo = TouchComboBox(host)
        combo.addItems([f'Gauge profile {i}' for i in range(18)])
        combo.show()
        combo.showPopup()
        self.app.processEvents()
        dialog = combo._touch_popup_dialog
        overlay = combo._touch_popup_overlay
        self.assertIs(dialog.parentWidget(), overlay)
        self.assertFalse(dialog.isWindow())
        self.assertTrue(host.rect().contains(dialog.geometry()))
        option_buttons = [button for button in dialog.findChildren(QPushButton)
                          if button.objectName() == 'touchSelectionOption']
        self.assertEqual(len(option_buttons), 18)
        for i, button in enumerate(option_buttons):
            self.assertEqual(button.height(), OPTION_HEIGHT)
            for other in option_buttons[i + 1:]:
                self.assertFalse(button.geometry().intersects(other.geometry()))
        dialog.reject()
        self.app.processEvents()
        host.close()

    def test_long_list_scrolls_in_short_host(self):
        host = QDialog()
        host.resize(520, 300)
        host.show()
        combo = TouchComboBox(host)
        combo.addItems([f'Gauge {i}' for i in range(30)])
        combo.show()
        combo.showPopup()
        self.app.processEvents()
        scroll = combo._touch_popup_dialog.findChild(QScrollArea, 'touchSelectionScroll')
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        combo._touch_popup_dialog.reject()
        self.app.processEvents()
        host.close()


if __name__ == '__main__':
    unittest.main()
