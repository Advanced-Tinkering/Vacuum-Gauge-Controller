"""Degas confirmation state machine and dynamic pressure fit (no Qt required)."""
import ast
from pathlib import Path
import unittest

from degas_monitor import DegasMonitor
from responsive_text import fit_font_pixels

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'main.py').read_text(encoding='utf-8')


class DegasMonitorTests(unittest.TestCase):
    def test_command_does_not_mean_confirmed(self):
        m = DegasMonitor()
        m.requested(True, 10.0)
        self.assertEqual(m.state, 'requested')
        self.assertIn('REQUESTED', m.display(10.0)[0])
        # A cached frame before the command may not be used as confirmation.
        m.observe(True, sample_time=9.9, now=10.1)
        self.assertEqual(m.state, 'requested')
        # Even a fresh non-Degas status is not confirmation.
        m.observe(False, sample_time=10.2, now=10.2)
        self.assertEqual(m.state, 'requested')
        m.observe(True, sample_time=10.5, now=10.5)
        self.assertEqual(m.state, 'active')
        self.assertIn('ACTIVE', m.display(10.6)[0])

    def test_no_confirmation_timeout(self):
        m = DegasMonitor()
        m.requested(True, 1.0)
        m.tick(6.1)
        self.assertEqual(m.state, 'not_confirmed')
        self.assertIn('NOT CONFIRMED', m.display(6.1)[0])
        m.tick(22.0)
        self.assertEqual(m.state, 'idle')

    def test_remote_start_and_normal_finish(self):
        m = DegasMonitor()
        m.observe(True, 2.0, 2.0)
        self.assertEqual(m.state, 'active')
        m.observe(False, 4.0, 4.0)
        self.assertEqual(m.state, 'finished')
        self.assertIn('FINISHED', m.display(4.0)[0])

    def test_three_minutes_does_not_override_actual_gauge_state(self):
        m = DegasMonitor()
        m.requested(True, 0.0)
        m.observe(True, 1.0, 1.0)
        m.observe(True, 185.0, 185.0)
        self.assertEqual(m.state, 'active')
        self.assertIn('00:00', m.display(185.0)[0])

    def test_active_link_loss_and_recovery(self):
        m = DegasMonitor()
        m.requested(True, 1.0)
        m.observe(True, 1.5, 1.5)
        m.tick(4.0)
        self.assertEqual(m.state, 'signal_lost')
        self.assertIn('UNKNOWN', m.display(4.0)[0])
        m.observe(True, 4.1, 4.1)
        self.assertEqual(m.state, 'active')
        m.observe(False, 4.5, 4.5)
        self.assertEqual(m.state, 'finished')

    def test_stop_requires_new_frame(self):
        m = DegasMonitor()
        m.requested(True, 10.0)
        m.observe(True, 10.2, 10.2)
        m.requested(False, 11.0)
        self.assertEqual(m.state, 'stopping')
        m.observe(False, 10.5, 11.1)  # Cached old status
        self.assertEqual(m.state, 'stopping')
        m.observe(True, 11.1, 11.1)
        self.assertEqual(m.state, 'stopping')
        m.observe(False, 11.2, 11.2)
        self.assertEqual(m.state, 'stopped')

    def test_stop_timeout_warning(self):
        m = DegasMonitor()
        m.requested(False, 10.0)
        m.tick(16.0)
        self.assertEqual(m.state, 'stop_unconfirmed')

    def test_reused_or_old_frames_cannot_keep_status_fresh(self):
        m = DegasMonitor()
        m.observe(True, 1.0, 1.0)
        m.observe(True, 1.0, 2.9)
        self.assertEqual(m.state, 'active')
        m.observe(True, 1.0, 3.2)
        self.assertEqual(m.state, 'signal_lost')
        m.observe(False, 2.0, 5.0)  # Already too old
        self.assertEqual(m.state, 'signal_lost')


class PressureFitTests(unittest.TestCase):
    @staticmethod
    def measure(px, text):
        return len(text) * px // 2, px + 4

    def test_font_decreases_with_available_width(self):
        text = '1.234e-06'
        wide = fit_font_pixels(text, 1000, 250, 190, self.measure)
        narrow = fit_font_pixels(text, 320, 250, 86, self.measure)
        self.assertGreater(wide, narrow)
        self.assertLessEqual(self.measure(narrow, text)[0], 320)

    def test_height_and_message_fit(self):
        size = fit_font_pixels('NO GAUGE CONNECTED', 320, 43, 52, self.measure)
        self.assertLessEqual(self.measure(size, 'NO GAUGE CONNECTED')[1], 43)
        self.assertLessEqual(self.measure(size, 'NO GAUGE CONNECTED')[0], 320)

    def test_tiny_zero_width_returns_minimum(self):
        self.assertEqual(fit_font_pixels('x', 0, 10, 190, self.measure), 12)


class IntegrationContracts(unittest.TestCase):
    def test_no_send_time_countdown_assumes_degas(self):
        self.assertIn('state.degas_monitor.requested(', SOURCE)
        self.assertIn('state.degas_monitor.observe(', SOURCE)
        self.assertIn('state.degas_monitor.tick(now)', SOURCE)
        self.assertNotIn('degas_active_until', SOURCE)
        self.assertIn('serial_port.last_frame_time', SOURCE)
        self.assertIn('serial_port.last_frame.get("sensor_name") == state.sensor.name', SOURCE)

    def test_fit_runs_on_resize_and_display_visibility_change(self):
        tree = ast.parse(SOURCE)
        clazz = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == 'ResponsivePressureLabel')
        methods = {node.name for node in clazz.body if isinstance(node, ast.FunctionDef)}
        for name in ('resizeEvent', 'showEvent', 'setText', '_fit_to_width', 'request_fit'):
            self.assertIn(name, methods)
        self.assertIn('self.big_pressure = ResponsivePressureLabel', SOURCE)
        self.assertIn('refresh_panels=None if display_changed else changed_indices', SOURCE)
        self.assertIn('self.big_pressure.set_width_mode(dual_view)', SOURCE)
        self.assertIn('value_row.addWidget(self.big_pressure, 1)', SOURCE)

    def test_ui_shows_live_status_in_settings(self):
        self.assertIn('self._serial_status_timer.timeout.connect(self.update_serial_group)', SOURCE)
        self.assertIn('Degas confirmation:', SOURCE)
        self.assertIn('APP_TITLE', SOURCE)


if __name__ == '__main__':
    unittest.main()
