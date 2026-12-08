from __future__ import annotations

import math
import tempfile
import time
import unittest
from pathlib import Path

from analog_filter import AnalogVoltageFilter
from alarm_limits import limit_alarm_kind
from config_io import load_config_with_backup, migrate_config, validate_config
from graph_utils import scale_with_alarm_limits
from runtime_state import AlarmCondition, AlarmDelay, AlarmKind, AlarmRuntime, highest_priority_alarm
from settings_writer import SettingsWriter


class V269FeatureTests(unittest.TestCase):
    def test_filter_off_transparent(self):
        f = AnalogVoltageFilter()
        for i, x in enumerate((5.5, 5.8, 5.3)):
            self.assertEqual(f.update(x, i / 4, 0), x)

    def test_filter_rejects_single_spike_but_follows_sustained_change(self):
        f = AnalogVoltageFilter()
        for t in (0, 0.25, 0.5):
            f.update(5.80, t, 1)
        spike = f.update(6.5, 0.75, 1)
        self.assertAlmostEqual(spike, 5.80, places=8)
        for t in (1, 1.25, 1.5, 2, 3, 5):
            value = f.update(6.0, t, 1)
        self.assertGreater(value, 5.9)
        self.assertLess(value, 6.01)

    def test_filter_preserves_first_sample_and_rejects_invalid(self):
        f = AnalogVoltageFilter()
        self.assertEqual(f.update(4.3, 1, 1), 4.3)
        with self.assertRaises(ValueError):
            f.update(float('nan'), 2, 1)

    def test_analog_filter_settings_validated_and_restored(self):
        conf = migrate_config({"channels": [{"measurement_source": "analog", "analog_filter_seconds": 2}]})
        validate_config(conf)
        with self.assertRaises(ValueError):
            validate_config(migrate_config({"channels": [{"analog_filter_seconds": -1}]}))

    def test_alarm_thresholds_both_channels_and_hysteresis(self):
        self.assertEqual(limit_alarm_kind(3.2, 3.3, 4.5, True, True), "low")
        self.assertEqual(limit_alarm_kind(5.0, 3.3, 4.5, True, True), "high")
        self.assertEqual(limit_alarm_kind(3.4, 3.3, 4.5, True, True), None)
        self.assertEqual(limit_alarm_kind(3.35, 3.3, 4.5, True, True, "low", 2), "low")
        self.assertEqual(limit_alarm_kind(4.45, 3.3, 4.5, True, True, "high", 2), "high")
        self.assertIsNone(limit_alarm_kind(9.0, 3.3, 4.5, True, False))

    def test_delay_then_audible_chain_with_acknowledgment(self):
        delay = AlarmDelay()
        runtime = AlarmRuntime()
        low = AlarmCondition(AlarmKind.LOW, 'LOW PRESSURE ALARM')
        self.assertIsNone(delay.update(low, 0.5, now=0))
        committed = delay.update(low, 0.5, now=0.6)
        self.assertEqual(committed.kind, AlarmKind.LOW)
        events = runtime.observe(committed.kind, committed.text)
        self.assertEqual(len(events), 1)
        self.assertEqual(highest_priority_alarm([runtime.audible_condition.kind]), AlarmKind.LOW)
        runtime.acknowledge()
        self.assertIsNone(runtime.audible_condition)
        delay.update(None, 0.5, now=1)
        self.assertIsNone(delay.update(None, 0.5, now=1.6))
        runtime.observe(None, '')
        self.assertIsNone(runtime.condition)

    def test_graph_includes_close_alarm_limits(self):
        bounds, distant = scale_with_alarm_limits((2.5, 3.5), [('low', 2.4), ('high', 3.8)])
        self.assertEqual(bounds, (2.4, 3.8))
        self.assertEqual(distant, {})

    def test_far_limit_does_not_compress_graph(self):
        bounds, distant = scale_with_alarm_limits((-6.15, -5.85), [('lower', -10), ('upper', -2)])
        self.assertEqual(bounds, (-6.15, -5.85))
        self.assertEqual(distant, {"lower": "below", "upper": "above"})

    def test_backup_and_latest_settings_flush_on_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            writer=SettingsWriter(root/'config.json', root/'config.backup.json')
            writer.save({'channels':[{'analog_filter_seconds':1,'measurement_source':'analog'}]})
            writer.save({'channels':[{'analog_filter_seconds':2,'measurement_source':'analog'}]})
            writer.close()
            result, source = load_config_with_backup(root/'config.json',root/'config.backup.json')
            self.assertEqual(source, 'primary')
            self.assertEqual(result['channels'][0]['analog_filter_seconds'], 2)
            self.assertTrue((root/'config.backup.json').exists())

    def test_source_contracts_for_ui_and_logging(self):
        source=(Path(__file__).resolve().parents[1]/'main.py').read_text()
        for code in ('window.showMaximized()', 'QSizePolicy.Policy.Ignored',
                     'self._render_alarm_limit_markers()', 'self._buttons.setEnabled(False)',
                     'self._config_writer.save(data)', 'analog_filter_combo',
                     'scale_with_alarm_limits(', 'limit_alarm_kind('):
            self.assertIn(code, source)
        self.assertNotIn('abs(exponent_coordinate - nearest_decade) > 1e-6', source)

if __name__ == '__main__':
    unittest.main()
