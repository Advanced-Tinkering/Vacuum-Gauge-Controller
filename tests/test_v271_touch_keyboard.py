"""Touch keyboard validation and GUI integration regression contracts.

Qt visual/interaction smoke testing additionally runs on Raspberry Pi.
"""
from __future__ import annotations

import ast
import math
from pathlib import Path
import unittest

from touch_input_validation import valid_touch_input

ROOT = Path(__file__).resolve().parents[1]


class TouchKeyboardValidationTests(unittest.TestCase):
    def test_scientific_input(self):
        for value in ('3.5E-4', '1e+2', '-2.0E-8', '.5e-3', '1.', '+4e-4', ' 1e-5 '):
            with self.subTest(value=value):
                self.assertTrue(valid_touch_input(value, 'number'))

    def test_reject_unfinished_or_non_finite(self):
        for value in ('', ' ', '.', '-', 'E', '1E', '1E-', 'nan', 'NaN', 'inf', 'Infinity', '2 3', 'abc'):
            with self.subTest(value=value):
                self.assertFalse(valid_touch_input(value, 'number'))

    def test_filename_input(self):
        self.assertTrue(valid_touch_input('My measurement_04', 'text'))
        self.assertTrue(valid_touch_input('Test-01.23', 'text'))
        self.assertFalse(valid_touch_input(' ', 'text'))

    def test_unknown_mode(self):
        with self.assertRaises(ValueError):
            valid_touch_input('1', 'wrong')

    def test_main_wires_alarm_and_recording(self):
        source = (ROOT/'main.py').read_text(encoding='utf-8')
        ast.parse(source)
        for token in (
            'self.lower_edit=TouchNumberLineEdit(',
            'self.upper_edit=TouchNumberLineEdit(',
            'self.alarm_delay_edit = TouchNumberLineEdit(',
            'self.alarm_hysteresis_edit = TouchNumberLineEdit(',
            'name, ok = TouchKeyboardDialog.get_text(',
        ):
            with self.subTest(token=token):
                self.assertIn(token, source)
        self.assertIn('APP_TITLE', source)

    def test_keyboard_has_exponent_and_filename_keys(self):
        source = (ROOT/'touch_keyboard.py').read_text(encoding='utf-8')
        ast.parse(source)
        self.assertIn('"e"', source)
        self.assertIn('"Backspace"', source)
        self.assertIn('"Shift"', source)
        self.assertIn('"Space"', source)
        self.assertIn('dialog.exec()', source)
        self.assertIn('self.setText(dialog.value())', source)


if __name__ == '__main__':
    unittest.main()
