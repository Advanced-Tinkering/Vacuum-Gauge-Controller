from __future__ import annotations
import ast
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SOURCE=(ROOT/'main.py').read_text(encoding='utf-8')
class UIContractTests(unittest.TestCase):
    def test_main_ast(self): ast.parse(SOURCE)
    def test_primary_tabs(self):
        for title in ('"General"','"Channel 1"','"Channel 2"'): self.assertIn(title,SOURCE)
    def test_collapsible_sections(self):
        self.assertIn('class CollapsibleSection',SOURCE)
        for title in ('"Measurement"','"Display"','"Graph"','"Alarm"','"Advanced"'): self.assertIn(f'CollapsibleSection({title}',SOURCE)
    def test_alarm_actions(self):
        self.assertIn('def acknowledge_alarm',SOURCE);self.assertIn('def dismiss_alarm',SOURCE);self.assertIn('This alarm will no longer be shown.',SOURCE)
    def test_recording_modes_and_events(self):
        self.assertIn('"standard"',SOURCE);self.assertIn('"diagnostic"',SOURCE);self.assertIn('"record_type":"EVENT"',SOURCE)
    def test_power_guard(self):
        self.assertIn('def _running_on_raspberry_pi',SOURCE);self.assertRegex(SOURCE, r'\[\"systemctl\",\s*command\]')
    def test_metadata_options(self):
        for name in ('show_detection','show_sensor_voltage','show_uncorrected_pressure','show_rs485_secondary'): self.assertIn(name,SOURCE)
if __name__=='__main__': unittest.main()
