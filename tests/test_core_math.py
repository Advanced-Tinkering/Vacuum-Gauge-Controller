from __future__ import annotations

import unittest

from core_math import SafeFormula, interpolate_table, parse_custom_table


class CoreMathTests(unittest.TestCase):
    def test_caret_power_notation(self) -> None:
        formula = SafeFormula("V^2 + 1")
        self.assertEqual(formula.evaluate({"V": 3.0}), 10.0)

    def test_disallowed_attribute_access(self) -> None:
        with self.assertRaises(ValueError):
            SafeFormula("V.__class__")

    def test_table_parser(self) -> None:
        points = parse_custom_table(
            "0, 0\n2 -> 8000\n10 = 60000"
        )
        self.assertEqual(
            points,
            [(0.0, 0.0), (2.0, 8000.0), (10.0, 60000.0)],
        )

    def test_table_interpolation(self) -> None:
        points = [(0.0, 0.0), (2.0, 8000.0), (10.0, 60000.0)]
        self.assertAlmostEqual(
            interpolate_table(points, 5.0),
            27500.0,
        )


if __name__ == "__main__":
    unittest.main()
