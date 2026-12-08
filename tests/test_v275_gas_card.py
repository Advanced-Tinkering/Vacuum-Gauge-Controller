"""Non-Qt tests for the single-height, combined gas-correction display."""

from pathlib import Path
import unittest

from gas_correction_display import format_gas_correction

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'main.py').read_text(encoding='utf-8')


class CorrectionFormattingTests(unittest.TestCase):
    def test_reference_gas_display_always_one(self):
        for defined, pressure_valid in ((True, True), (False, True), (False, False)):
            label, detail = format_gas_correction(
                gas='Air', factor=1.0, defined=defined, region='No matching gas-correction range',
                pressure_valid=pressure_valid,
            )
            self.assertEqual(label, 'C = 1')
            self.assertIn('reference gas', detail)

    def test_argon_hot_cathode_and_pirani(self):
        for factor, expected in ((0.8, 'C = 0.8'), (1.7, 'C = 1.7')):
            label, detail = format_gas_correction(
                gas='Ar', factor=factor, defined=True, region='BPG402-S calibration',
            )
            self.assertEqual(label, expected)
            self.assertIn('applied', detail)

    def test_undefined_factor_is_not_misrepresented_as_one(self):
        label, detail = format_gas_correction(
            gas='Ar', factor=1.0, defined=False,
            region='No matching gas-correction range',
        )
        self.assertEqual(label, 'C = N/A')
        self.assertIn('uncorrected', detail)

    def test_invalid_pressure_is_not_reported_as_valid_correction(self):
        label, _ = format_gas_correction(
            gas='Ar', factor=1.7, defined=True, region='Pirani', pressure_valid=False,
        )
        self.assertEqual(label, 'C = —')

    def test_non_air_reference_gas(self):
        label, _ = format_gas_correction(
            gas='N2', factor=1.0, defined=False, region='', reference_gas='N2',
        )
        self.assertEqual(label, 'C = 1')


class DashboardContractTests(unittest.TestCase):
    def test_horizontal_in_single_card_without_new_dashboard_row(self):
        self.assertIn('gas_line = QHBoxLayout()', SOURCE)
        self.assertIn('card_layout.addLayout(gas_line)', SOURCE)
        self.assertIn('gas_line.addWidget(value)', SOURCE)
        self.assertIn('gas_line.addWidget(self.gas_correction_inline)', SOURCE)
        self.assertIn('"MEASURED GAS  /  CORRECTION"', SOURCE)
        self.assertIn('self.info_cards[1].hide()', SOURCE)
        self.assertIn('self.info_row.setVisible(s.show_gas)', SOURCE)
        self.assertNotIn('"GAS CORRECTION", self.calibration_value.text()', SOURCE)

    def test_single_visibility_control(self):
        self.assertIn('QCheckBox("Measured gas & correction")', SOURCE)
        self.assertIn('c.show_calibration=c.show_gas;', SOURCE)
        self.assertNotIn('self.show_calibration_box', SOURCE)
        self.assertIn('config.get("show_calibration", True)', SOURCE)

    def test_pump_cards_keep_original_three_value_layout(self):
        self.assertIn('for card_index in range(3)', SOURCE)
        self.assertIn('self.gas_correction_separator.hide()', SOURCE)
        self.assertIn('self.calibration_value.hide()', SOURCE)
        self.assertIn('self.gas_value.setWordWrap(True)', SOURCE)

    def test_other_measurement_math_untouched(self):
        self.assertIn('"software_version": SOFTWARE_VERSION', SOURCE)
        self.assertIn('s.factor_defined', SOURCE)
        self.assertIn('self._set_gas_correction_display(pressure_valid=True)', SOURCE)
        self.assertIn('self._set_gas_correction_display(pressure_valid=False)', SOURCE)


if __name__ == '__main__':
    unittest.main()
