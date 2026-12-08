"""V2.83 regression tests: smaller touch options and no unnecessary scrolling."""
from __future__ import annotations

import ast
from pathlib import Path
import unittest

from touch_selection_geometry import (
    OPTION_HEIGHT, OPTION_SPACING, FOOTER_HEIGHT, MIN_COLUMN_WIDTH,
    plan_selection_geometry,
)

ROOT = Path(__file__).resolve().parents[1]


class AdaptiveGeometryTests(unittest.TestCase):
    def test_modestly_smaller_but_touch_friendly(self):
        self.assertGreaterEqual(OPTION_HEIGHT, 80)
        self.assertLess(OPTION_HEIGHT, 100)
        self.assertGreaterEqual(OPTION_SPACING, 8)
        self.assertGreaterEqual(FOOTER_HEIGHT, 48)
        self.assertGreaterEqual(MIN_COLUMN_WIDTH, 200)

    def test_two_options_remain_compact_one_column(self):
        plan = plan_selection_geometry(2, 760, 440)
        self.assertEqual((plan.rows, plan.columns), (2, 1))
        self.assertFalse(plan.scroll_needed)
        self.assertLess(plan.panel_height, 350)

    def test_nine_short_options_fit_without_scroll_on_800x480_host(self):
        # The widget reserves 40 px on each screen dimension for the overlay.
        plan = plan_selection_geometry(9, 760, 440)
        self.assertEqual((plan.rows, plan.columns), (3, 3))
        self.assertFalse(plan.scroll_needed)
        self.assertLessEqual(plan.panel_height, 440)

    def test_six_options_fit_on_760x420_host(self):
        plan = plan_selection_geometry(6, 720, 380)
        self.assertFalse(plan.scroll_needed)
        self.assertGreaterEqual(plan.columns, 2)

    def test_wider_names_take_priority_over_extra_columns(self):
        narrow = plan_selection_geometry(8, 760, 440)
        wide = plan_selection_geometry(8, 760, 440, minimum_column_width=325)
        self.assertEqual(narrow.columns, 3)
        self.assertEqual(wide.columns, 2)
        self.assertFalse(narrow.scroll_needed)
        self.assertTrue(wide.scroll_needed)

    def test_many_choices_still_scroll_without_shrinking_buttons(self):
        plan = plan_selection_geometry(30, 760, 440)
        self.assertTrue(plan.scroll_needed)
        self.assertGreater(plan.content_height, plan.viewport_height)
        self.assertEqual(plan.rows, 10)

    def test_small_hosts_never_exceed_available_area(self):
        for width, height in [(320, 220), (520, 300), (760, 440), (960, 600)]:
            for count in (1, 2, 4, 6, 9, 20, 40):
                with self.subTest(width=width, height=height, count=count):
                    plan = plan_selection_geometry(count, width, height)
                    self.assertLessEqual(plan.panel_width, width)
                    self.assertLessEqual(plan.panel_height, height)
                    self.assertGreaterEqual(plan.rows * plan.columns, count)
                    self.assertGreater(plan.viewport_height, 0)

    def test_source_contracts(self):
        src = (ROOT / 'touch_widgets.py').read_text(encoding='utf-8')
        main = (ROOT / 'main.py').read_text(encoding='utf-8')
        self.assertIn('QFontMetrics(font)', src)
        self.assertIn('minimum_column_width=column_width', src)
        self.assertIn('button.setFixedHeight(self._OPTION_HEIGHT)', src)
        self.assertIn('grid.setRowMinimumHeight(row, self._OPTION_HEIGHT)', src)
        self.assertIn('if geometry.scroll_needed:', src)
        self.assertIn('outer.insertWidget(1, options_widget)', src)
        self.assertIn('outer.insertWidget(1, scroll)', src)
        self.assertIn('footer.addWidget(cancel)', src)
        self.assertIn('APP_TITLE', main)
        for filename in ('touch_selection_geometry.py', 'touch_widgets.py', 'main.py'):
            ast.parse((ROOT / filename).read_text(encoding='utf-8'))


try:
    from PySide6.QtWidgets import QApplication, QDialog, QScrollArea, QPushButton
    from touch_widgets import TouchComboBox
    HAS_QT = True
except ImportError:
    HAS_QT = False


@unittest.skipUnless(HAS_QT, 'PySide6 unavailable; run on Raspberry Pi')
class QtSelectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_eight_short_choices_need_no_scroll(self):
        host = QDialog()
        host.resize(800, 480)
        host.show()
        combo = TouchComboBox(host)
        combo.addItems([f'Gas {i}' for i in range(8)])
        combo.show()
        combo.showPopup()
        self.app.processEvents()
        dialog = combo._touch_popup_dialog
        buttons = dialog.findChildren(QPushButton, 'touchSelectionOption')
        self.assertEqual(len(buttons), 8)
        self.assertIsNone(dialog.findChild(QScrollArea, 'touchSelectionScroll'))
        self.assertTrue(all(b.height() == OPTION_HEIGHT for b in buttons))
        self.assertEqual(len({b.geometry().x() for b in buttons}), 3)
        cancel = dialog.findChild(QPushButton, 'touchSelectionCancel')
        from PySide6.QtCore import QPoint
        bottom = max(button.mapTo(dialog, QPoint(0, button.height())).y() for button in buttons)
        self.assertGreaterEqual(cancel.mapTo(dialog, QPoint(0, 0)).y(), bottom)
        dialog.reject()
        self.app.processEvents()
        host.close()

    def test_long_30_choice_list_uses_scroll(self):
        host = QDialog()
        host.resize(800, 480)
        host.show()
        combo = TouchComboBox(host)
        combo.addItems([f'Gauge {i}' for i in range(30)])
        combo.show()
        combo.showPopup()
        self.app.processEvents()
        dialog = combo._touch_popup_dialog
        scroll = dialog.findChild(QScrollArea, 'touchSelectionScroll')
        self.assertIsNotNone(scroll)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        dialog.reject()
        self.app.processEvents()
        host.close()


if __name__ == '__main__':
    unittest.main()
