"""V2.82: real-size buttons and content-driven compact touch selection panels."""
from __future__ import annotations

import ast
from pathlib import Path
import unittest

from touch_selection_geometry import (
    OPTION_HEIGHT, OPTION_SPACING, plan_selection_geometry,
)

ROOT = Path(__file__).resolve().parents[1]


class CompactPickerGeometryTests(unittest.TestCase):
    def test_two_options_are_large_but_dialog_compact(self):
        plan = plan_selection_geometry(2, 960, 700)
        self.assertGreaterEqual(OPTION_HEIGHT, 80)
        self.assertGreaterEqual(OPTION_SPACING, 8)
        self.assertEqual(plan.columns, 1)
        self.assertEqual(plan.rows, 2)
        self.assertFalse(plan.scroll_needed)
        self.assertLess(plan.panel_height, 410)
        self.assertGreaterEqual(plan.content_height, 2 * OPTION_HEIGHT)

    def test_height_increases_only_with_choices_until_scroll(self):
        plans = [plan_selection_geometry(n, 960, 700) for n in (1, 2, 3)]
        self.assertTrue(all(not p.scroll_needed for p in plans))
        self.assertLess(plans[0].panel_height, plans[1].panel_height)
        self.assertLess(plans[1].panel_height, plans[2].panel_height)

    def test_long_list_still_scrolls(self):
        plan = plan_selection_geometry(20, 760, 420)
        self.assertTrue(plan.scroll_needed)
        self.assertLessEqual(plan.panel_height, 420)
        self.assertGreater(plan.content_height, plan.viewport_height)

    def test_widget_configuration_contract(self):
        widget = (ROOT / "touch_widgets.py").read_text(encoding="utf-8")
        stylesheet = (ROOT / "main.py").read_text(encoding="utf-8")
        self.assertIn('options_widget.setFixedHeight(geometry.content_height)', widget)
        self.assertIn('button.setFixedHeight(self._OPTION_HEIGHT)', widget)
        self.assertIn('grid.setRowMinimumHeight(row, self._OPTION_HEIGHT)', widget)
        self.assertIn('button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)', widget)
        self.assertIn('if geometry.scroll_needed:', widget)
        self.assertIn('outer.insertWidget(1, options_widget)', widget)
        self.assertIn('scroll.setFixedHeight(geometry.viewport_height)', widget)
        self.assertIn('outer.insertWidget(1, scroll)', widget)
        self.assertIn('footer.addWidget(cancel)', widget)
        self.assertIn('border: 2px solid {strong_border};', stylesheet)
        for src in ('touch_widgets.py', 'touch_selection_geometry.py', 'main.py'):
            ast.parse((ROOT / src).read_text(encoding='utf-8'))


try:
    from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QScrollArea
    from touch_widgets import TouchComboBox
    HAS_QT = True
except ImportError:
    HAS_QT = False


@unittest.skipUnless(HAS_QT, 'PySide6 unavailable; verify on Raspberry Pi')
class QtCompactPickerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_two_options_fill_compact_panel(self):
        host = QDialog()
        host.resize(900, 640)
        host.show()
        combo = TouchComboBox(host)
        combo.addItems(['Vacuum gauge', 'Custom analog sensor'])
        combo.show()
        combo.showPopup()
        self.app.processEvents()
        dialog = combo._touch_popup_dialog
        buttons = dialog.findChildren(QPushButton, 'touchSelectionOption')
        self.assertEqual(len(buttons), 2)
        self.assertIsNone(dialog.findChild(QScrollArea, 'touchSelectionScroll'))
        self.assertTrue(all(button.height() == OPTION_HEIGHT for button in buttons))
        self.assertFalse(buttons[0].geometry().intersects(buttons[1].geometry()))
        self.assertLess(dialog.height(), 410)
        cancel = dialog.findChild(QPushButton, 'touchSelectionCancel')
        from PySide6.QtCore import QPoint
        lower_option_bottom = max(button.mapTo(dialog, QPoint(0, button.height())).y()
                                  for button in buttons)
        cancel_top = cancel.mapTo(dialog, QPoint(0, 0)).y()
        self.assertGreaterEqual(cancel_top, lower_option_bottom)
        dialog.reject()
        self.app.processEvents()
        host.close()

    def test_many_options_preserve_row_heights_and_scroll(self):
        host = QDialog()
        host.resize(760, 450)
        host.show()
        combo = TouchComboBox(host)
        combo.addItems([f'Gauge option {i}' for i in range(30)])
        combo.show()
        combo.showPopup()
        self.app.processEvents()
        dialog = combo._touch_popup_dialog
        scroll = dialog.findChild(QScrollArea, 'touchSelectionScroll')
        self.assertIsNotNone(scroll)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        self.assertTrue(all(button.height() == OPTION_HEIGHT
                            for button in dialog.findChildren(QPushButton, 'touchSelectionOption')))
        dialog.reject()
        self.app.processEvents()
        host.close()


if __name__ == '__main__':
    unittest.main()
