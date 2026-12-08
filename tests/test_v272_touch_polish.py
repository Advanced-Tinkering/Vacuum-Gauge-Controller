"""Regression tests for lowercase exponent notation and compact recording prompt."""
from pathlib import Path
import ast
import unittest

from touch_input_validation import normalize_numeric_exponent, valid_touch_input

ROOT = Path(__file__).resolve().parents[1]

class TouchPolishTests(unittest.TestCase):
    def test_lowercase_scientific_notation(self):
        for before, after in [('3.5E-4', '3.5e-4'), ('1e+6', '1e+6'),
                              ('-.25E+2', '-.25e+2'), ('4', '4')]:
            with self.subTest(before=before):
                self.assertEqual(normalize_numeric_exponent(before), after)
                self.assertTrue(valid_touch_input(after, 'number'))

    def test_invalid_scientific_input_is_still_rejected(self):
        for value in ['1E', '1e-', 'e5', 'nan', '1E2E3']:
            self.assertFalse(valid_touch_input(normalize_numeric_exponent(value), 'number'))

    def test_text_names_are_not_case_normalized(self):
        self.assertTrue(valid_touch_input('ExampleName', 'text'))
        self.assertEqual(normalize_numeric_exponent('1E-3'), '1e-3')
        # The UI applies exponent normalization only in numeric mode.
        source = (ROOT / 'touch_keyboard.py').read_text(encoding='utf-8')
        self.assertIn('if self.mode == "number":', source)
        self.assertIn('if mode == "number":', source)
        self.assertIn('else value)', source)

    def test_compact_recording_dialog(self):
        source = (ROOT / 'touch_keyboard.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        self.assertIn('self.entry.setPlaceholderText("1.2e-3" if mode == "number" else "Recording name")', source)
        self.assertIn('QLabel(prompt or "Enter a number (for example, 1.2e-3):")', source)
        self.assertNotIn('QLabel(prompt or (', source)
        self.assertNotIn('else "Recording name:"', source)
        self.assertIn('color: #171717', source)
        self.assertIn('background: #ffffff', source)
        self.assertIn('label.setMaximumHeight(24)', source)
        self.assertIn('desired_height', source)
        self.assertTrue(tree.body)

    def test_keyboard_key_and_version(self):
        keyboard = (ROOT / 'touch_keyboard.py').read_text(encoding='utf-8')
        self.assertIn('["1", "2", "3", "e"]', keyboard)
        self.assertNotIn('["1", "2", "3", "E"]', keyboard)
        main = (ROOT / 'main.py').read_text(encoding='utf-8')
        self.assertIn('APP_TITLE', main)
        self.assertIn('TouchKeyboardDialog.get_text(', main)

if __name__ == '__main__':
    unittest.main()
