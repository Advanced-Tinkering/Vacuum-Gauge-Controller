"""V2.81 regressions: readable option targets and footer Cancel placement.

Qt-specific assertions run on a Raspberry Pi with PySide6. The pure geometry
and source checks run on ordinary Python installations.
"""
from __future__ import annotations

import ast
from pathlib import Path
import unittest

from touch_selection_geometry import (
    OPTION_HEIGHT,
    OPTION_SPACING,
    FOOTER_HEIGHT,
    MIN_COLUMN_WIDTH,
    plan_selection_geometry,
)

ROOT = Path(__file__).resolve().parents[1]


class GeometryTests(unittest.TestCase):
    def test_all_options_keep_larger_touch_targets(self):
        self.assertGreaterEqual(OPTION_HEIGHT, 72)
        self.assertGreaterEqual(OPTION_SPACING, 8)
        self.assertGreaterEqual(FOOTER_HEIGHT, 48)
        self.assertGreaterEqual(MIN_COLUMN_WIDTH, 200)
        for width, height in [(320, 220), (520, 350), (760, 420), (800, 480), (1024, 600)]:
            for count in (1, 3, 10, 24, 50):
                with self.subTest(host=(width, height), count=count):
                    plan = plan_selection_geometry(count, width, height)
                    self.assertLessEqual(plan.panel_width, width)
                    self.assertLessEqual(plan.panel_height, height)
                    self.assertGreater(plan.viewport_height, 0)
                    self.assertGreaterEqual(plan.rows * plan.columns, count)
                    self.assertEqual(plan.scroll_needed,
                                     plan.content_height > plan.viewport_height)

    def test_medium_host_keeps_full_height_and_scrolls(self):
        plan = plan_selection_geometry(16, 760, 420)
        self.assertGreaterEqual(plan.columns, 2)
        self.assertTrue(plan.scroll_needed)
        self.assertGreaterEqual(plan.content_height, plan.rows * OPTION_HEIGHT)

    def test_footer_is_below_scroll_area_in_source(self):
        source = (ROOT / 'touch_widgets.py').read_text(encoding='utf-8')
        self.assertIn('outer.insertWidget(1, scroll)', source)
        self.assertIn('outer.insertWidget(1, options_widget)', source)
        self.assertLess(source.index('footer.addStretch(1)'),
                        source.index('footer.addWidget(cancel)'))
        self.assertNotIn('header.addWidget(cancel)', source)
        self.assertIn('cancel.setFixedHeight(FOOTER_HEIGHT)', source)
        self.assertIn('button.setFixedHeight(self._OPTION_HEIGHT)', source)

    def test_python_ast(self):
        for name in ('main.py', 'touch_widgets.py', 'touch_selection_geometry.py'):
            with self.subTest(name=name):
                ast.parse((ROOT / name).read_text(encoding='utf-8'))


try:
    from PySide6.QtWidgets import QApplication, QDialog, QPushButton, QScrollArea
    from touch_widgets import TouchComboBox
    HAS_QT = True
except ImportError:
    HAS_QT = False


@unittest.skipUnless(HAS_QT, 'PySide6 not installed; run on Raspberry Pi')
class LiveQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_footer_below_options_and_tap_targets_not_compressed(self):
        host = QDialog()
        host.resize(800, 480)
        host.show()
        combo = TouchComboBox(host)
        combo.addItems([f'Sensor profile {i}' for i in range(18)])
        combo.show()
        combo.showPopup()
        self.app.processEvents()
        dialog = combo._touch_popup_dialog
        self.assertIsNotNone(dialog)
        scroll = dialog.findChild(QScrollArea, 'touchSelectionScroll')
        cancel = dialog.findChild(QPushButton, 'touchSelectionCancel')
        options = [b for b in dialog.findChildren(QPushButton)
                   if b.objectName() == 'touchSelectionOption']
        self.assertEqual(len(options), 18)
        self.assertTrue(all(b.height() == OPTION_HEIGHT for b in options))
        self.assertGreaterEqual(cancel.height(), FOOTER_HEIGHT)
        self.assertGreaterEqual(cancel.y(), scroll.y() + scroll.height())
        self.assertGreater(cancel.x(), dialog.width() // 2)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        dialog.reject()
        self.app.processEvents()
        host.close()


if __name__ == '__main__':
    unittest.main()
