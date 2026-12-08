from __future__ import annotations

import unittest
from time_utils import elapsed_time_scale

class TimeUtilsTests(unittest.TestCase):
    def test_seconds(self) -> None:
        self.assertEqual(elapsed_time_scale(59.9), ("s", 1.0))

    def test_minutes(self) -> None:
        self.assertEqual(elapsed_time_scale(60.0), ("min", 60.0))
        self.assertEqual(elapsed_time_scale(3599.9), ("min", 60.0))

    def test_hours(self) -> None:
        self.assertEqual(elapsed_time_scale(3600.0), ("h", 3600.0))
        self.assertEqual(elapsed_time_scale(86399.9), ("h", 3600.0))

    def test_days(self) -> None:
        self.assertEqual(elapsed_time_scale(86400.0), ("d", 86400.0))

if __name__ == "__main__":
    unittest.main()
