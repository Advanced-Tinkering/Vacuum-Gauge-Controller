from __future__ import annotations

import unittest

from graph_utils import padded_finite_range, smooth_range


class GraphUtilsTests(unittest.TestCase):
    def test_range_ignores_nan(self) -> None:
        result = padded_finite_range([1.0, float("nan"), 3.0])
        self.assertIsNotNone(result)
        lower, upper = result
        self.assertLess(lower, 1.0)
        self.assertGreater(upper, 3.0)

    def test_single_value_gets_nonzero_range(self) -> None:
        lower, upper = padded_finite_range([1e-6])
        self.assertLess(lower, 1e-6)
        self.assertGreater(upper, 1e-6)

    def test_empty_range(self) -> None:
        self.assertIsNone(
            padded_finite_range([float("nan"), float("inf")])
        )

    def test_smoothing_moves_toward_target(self) -> None:
        current = (0.0, 10.0)
        target = (10.0, 30.0)
        result = smooth_range(current, target, 0.033, 0.28)
        self.assertIsNotNone(result)
        self.assertGreater(result[0], current[0])
        self.assertLess(result[0], target[0])
        self.assertGreater(result[1], current[1])
        self.assertLess(result[1], target[1])

    def test_first_target_is_immediate(self) -> None:
        self.assertEqual(
            smooth_range(None, (1.0, 2.0), 0.033),
            (1.0, 2.0),
        )



if __name__ == "__main__":
    unittest.main()
