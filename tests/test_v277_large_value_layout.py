"""V2.77: guard against the initial tiny 'Large value only' font."""
from __future__ import annotations

import ast
import importlib.util
import os
from pathlib import Path
import unittest

from responsive_text import fit_font_pixels

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "main.py").read_text(encoding="utf-8")


class LayoutContracts(unittest.TestCase):
    def test_big_number_does_not_size_its_own_container(self):
        """Vertical sizeHint feedback caused a small font to stay small."""
        tree = ast.parse(SOURCE)
        responsive = next(
            node for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name == "ResponsivePressureLabel"
        )
        responsive_source = ast.get_source_segment(SOURCE, responsive)
        self.assertIn(
            "self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)",
            responsive_source,
        )
        self.assertIn("self.setMinimumSize(0, 0)", responsive_source)
        self.assertIn("not self.isVisible()", responsive_source)
        self.assertIn("self.request_fit()", responsive_source)

    def test_large_value_row_has_explicit_vertical_stretch(self):
        """A visible numeric row must grow independently of text height."""
        self.assertIn("value_layout.addLayout(value_row, 4)", SOURCE)
        self.assertIn("value_layout.addStretch(1)", SOURCE)
        self.assertIn("value_row.addWidget(self.big_pressure, 1)", SOURCE)

    def test_switching_and_resizing_refits_after_layout_transition(self):
        self.assertIn(
            "self.stack.currentChanged.connect(self._on_display_page_changed)",
            SOURCE,
        )
        self.assertIn("def _on_display_page_changed(self, _index: int)", SOURCE)
        self.assertIn("def resizeEvent(self, event)", SOURCE)
        self.assertIn("self.big_pressure.request_fit()", SOURCE)
        self.assertIn("APP_TITLE", SOURCE)

    def test_font_fits_normal_and_dual_widths(self):
        # Approximate a monospaced digit font with glyph height 1.2*px.
        measure = lambda px, text: (len(text) * round(px * .64), round(px * 1.2))
        text = "1.234e-06"
        large = fit_font_pixels(text, 850, 290, 190, measure)
        medium = fit_font_pixels(text, 390, 290, 86, measure)
        self.assertGreater(large, 80)
        self.assertGreater(large, medium)
        self.assertLessEqual(measure(large, text)[0], 850)
        self.assertLessEqual(measure(medium, text)[0], 390)


HAS_QT = (
    importlib.util.find_spec("PySide6") is not None
    and importlib.util.find_spec("pyqtgraph") is not None
)


@unittest.skipUnless(HAS_QT, "Needs PySide6 and pyqtgraph")
class LiveQtGeometryTests(unittest.TestCase):
    def test_large_value_font_grows_on_first_show_and_refits_after_resizing(self):
        """Run on the Raspberry Pi (or a workstation with Qt installed)."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import Qt, QTimer
        from PySide6.QtWidgets import (
            QApplication, QHBoxLayout, QLabel, QStackedWidget,
            QVBoxLayout, QWidget,
        )
        from main import ResponsivePressureLabel

        app = QApplication.instance() or QApplication([])
        root = QWidget()
        root.resize(1050, 650)
        root_layout = QVBoxLayout(root)
        stack = QStackedWidget()
        root_layout.addWidget(stack, 1)
        stack.addWidget(QLabel("Graph and value"))
        value_page = QWidget()
        value_layout = QVBoxLayout(value_page)
        value_layout.addStretch(1)
        number_row = QHBoxLayout()
        number = ResponsivePressureLabel("1.234e-06")
        number.setStyleSheet('font-family: "DejaVu Sans Mono"; font-weight: 800;')
        number.setAlignment(Qt.AlignmentFlag.AlignCenter)
        number_row.addWidget(number, 1)
        value_layout.addLayout(number_row, 4)
        value_layout.addWidget(QLabel("mbar"))
        value_layout.addStretch(1)
        stack.addWidget(value_page)
        stack.currentChanged.connect(lambda _: number.request_fit())
        root.show()
        app.processEvents()
        stack.setCurrentIndex(1)
        for _ in range(4):
            app.processEvents()
        font_pixels = number.font().pixelSize()
        self.assertGreater(font_pixels, 70, f"Unexpectedly small initial font: {font_pixels}")

        root.resize(510, 570)
        number.set_width_mode(True)
        for _ in range(4):
            app.processEvents()
        narrower_font = number.font().pixelSize()
        self.assertLess(narrower_font, font_pixels)
        self.assertLessEqual(number.fontMetrics().horizontalAdvance(number.text()), number.contentsRect().width())

        root.resize(1050, 650)
        number.set_width_mode(False)
        for _ in range(4):
            app.processEvents()
        self.assertGreater(number.font().pixelSize(), narrower_font)
        root.close()


if __name__ == "__main__":
    unittest.main()
