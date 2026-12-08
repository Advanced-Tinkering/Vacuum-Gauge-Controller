from __future__ import annotations

import unittest
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")


class AxisTypographyV79Tests(unittest.TestCase):
    def test_typographic_scientific_notation_is_used(self):
        self.assertIn("×10", SOURCE)
        self.assertIn('"⁻"', SOURCE)
        self.assertIn('"⁵"', SOURCE)

    def test_log_and_linear_use_same_formatter(self):
        self.assertGreaterEqual(SOURCE.count("self._scientific_label("), 2)

    def test_log_axis_now_includes_numerical_intermediate_ticks(self):
        self.assertIn("def tickValues(self, minVal, maxVal, size):", SOURCE)
        self.assertIn("math.log10(mantissa)", SOURCE)


if __name__ == "__main__":
    unittest.main()
