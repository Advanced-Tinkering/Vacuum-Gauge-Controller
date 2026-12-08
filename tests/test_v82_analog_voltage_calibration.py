from __future__ import annotations

import unittest

from core_math import apply_two_point_calibration
from config_io import CONFIG_VERSION, migrate_config


class AnalogVoltageCalibrationTests(unittest.TestCase):
    def test_identity_calibration(self):
        self.assertAlmostEqual(
            apply_two_point_calibration(4.2, 0.0, 0.0, 10.0, 10.0),
            4.2,
        )

    def test_gain_and_offset_calibration(self):
        self.assertAlmostEqual(
            apply_two_point_calibration(1.02, 1.02, 1.00, 9.05, 9.00),
            1.00,
            places=12,
        )
        self.assertAlmostEqual(
            apply_two_point_calibration(9.05, 1.02, 1.00, 9.05, 9.00),
            9.00,
            places=12,
        )

    def test_degenerate_points_are_rejected(self):
        with self.assertRaises(ValueError):
            apply_two_point_calibration(5.0, 2.0, 2.0, 2.0, 8.0)

    def test_old_config_migrates_with_calibration_disabled(self):
        migrated = migrate_config({"channels": [{}, {}]})
        self.assertEqual(migrated["config_version"], CONFIG_VERSION)
        for channel in migrated["channels"]:
            self.assertFalse(channel["analog_calibration_enabled"])
            self.assertEqual(channel["analog_cal_measured_v1"], 0.0)
            self.assertEqual(channel["analog_cal_reference_v1"], 0.0)
            self.assertEqual(channel["analog_cal_measured_v2"], 10.0)
            self.assertEqual(channel["analog_cal_reference_v2"], 10.0)


if __name__ == "__main__":
    unittest.main()
