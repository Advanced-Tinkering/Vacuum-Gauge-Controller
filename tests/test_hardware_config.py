from __future__ import annotations

import unittest

import hardware_config as hw


class HardwareConfigTests(unittest.TestCase):
    def test_voltage_divider(self) -> None:
        self.assertEqual(hw.MEAS_DIVIDER_TOP_OHM, 20_000.0)
        self.assertEqual(hw.MEAS_DIVIDER_BOTTOM_OHM, 2_490.0)
        self.assertAlmostEqual(hw.VOLTAGE_DIVIDER_RATIO, 2_490.0 / 22_490.0)
        self.assertAlmostEqual(hw.VOLTAGE_DIVIDER_MULTIPLIER, 22_490.0 / 2_490.0)
        self.assertAlmostEqual(hw.MAX_ADC_INPUT_AT_10V, 10.0 * 2_490.0 / 22_490.0)
        self.assertAlmostEqual(
            hw.MAX_ADC_INPUT_AT_10V * hw.VOLTAGE_DIVIDER_MULTIPLIER,
            10.0,
        )

    def test_ads1115_range(self) -> None:
        self.assertEqual(hw.ADS1115_GAIN, 1)
        self.assertAlmostEqual(hw.ADS1115_FULL_SCALE_V, 4.096)
        self.assertLess(hw.MAX_ADC_INPUT_AT_10V, hw.IDENT_SUPPLY_V)

    def test_adc_mapping(self) -> None:
        self.assertEqual(hw.MEAS_ADC_CHANNELS, (0, 1))
        self.assertEqual(hw.IDENT_ADC_CHANNELS, (2, 3))
        self.assertEqual(hw.ADS1115_ADDRESSES, (0x48, 0x49))
        self.assertEqual(hw.TMP112_ADDRESS, 0x4B)

    def test_identifier_network(self) -> None:
        self.assertEqual(hw.IDENT_PULLUP_OHM, 18_000.0)
        self.assertAlmostEqual(hw.IDENT_SUPPLY_V, 3.3)

    def test_gpio_mapping(self) -> None:
        self.assertEqual(hw.FAN_GPIO, 18)
        self.assertEqual(hw.BUZZER_GPIO, 19)
        self.assertEqual(hw.RS485_RTS_GPIO, 15)


if __name__ == "__main__":
    unittest.main()
