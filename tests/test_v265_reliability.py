"""Behavior regressions for calibration and separated RS485 freshness."""
from concurrent.futures import Future
import json
import math
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import test_reliability as helpers
import main as appmod
from config_io import load_config_with_backup
from recording_helpers import export_recording
from runtime_state import AlarmKind, ChannelMode, MeasurementStatus


class WireSerial:
    is_open = True
    timeout = 0.25

    def __init__(self, responder):
        self.responder = responder
        self.frames = []
        self.writes = []

    def reset_input_buffer(self):
        self.frames.clear()

    def write(self, request):
        self.writes.append(request)
        self.frames = list(self.responder(request))
        return len(request)

    def read_until(self, *args):
        return self.frames.pop(0) if self.frames else b""

    def flush(self):
        pass

    def close(self):
        self.is_open = False


def pfeiffer_reply(port, request, data):
    payload = request[:3].decode() + '10' + request[5:8].decode() + f'{len(data):02d}' + data
    return f'{payload}{port.checksum(payload):03d}\r'.encode()


class TransportTests(unittest.TestCase):
    def port(self, responder):
        port = appmod.PfeifferVacuumRS485Port('fake')
        port.timeout = 0.01
        port.serial = WireSerial(lambda request: responder(port, request))
        return port

    def test_pfeiffer_read_skips_echo_and_uses_reply(self):
        port = self.port(lambda p, q: [q, pfeiffer_reply(p, q, 'TC600')])
        self.assertEqual(port.query_raw(1, 349), (True, 'TC600'))

    def test_edwards_echo_is_skipped(self):
        port = self.port(lambda p, q: [q, b'=S800 0\r'])
        self.assertEqual(appmod.EdwardsSerial(port.exchange_ascii).query(0, 'S800', attempts=1), [0])

    def test_write_echo_without_device_is_not_confirmation(self):
        port = self.port(lambda p, q: [q])
        serial = port.serial
        with self.assertRaisesRegex(RuntimeError, 'not confirmed'):
            port.write_parameter(1, 10, 0, True)
        self.assertEqual(sum(q[3:5] == b'10' for q in serial.writes), 1)

    def test_identical_ack_without_echo_is_confirmed_by_readback(self):
        port = self.port(lambda p, q: [q] if q[3:5] == b'10' else [pfeiffer_reply(p, q, '111111')])
        self.assertEqual(port.write_parameter(1, 10, 0, True), 'Device acknowledged command')
        self.assertEqual(len(port.serial.writes), 2)

    def test_echo_plus_ack_and_readback(self):
        port = self.port(lambda p, q: [q, q] if q[3:5] == b'10' else [q, pfeiffer_reply(p, q, '111111')])
        self.assertEqual(port.write_parameter(1, 10, 0, True), 'Device acknowledged command')

    def test_wrong_readback_rejects_write_without_resending(self):
        port = self.port(lambda p, q: [q] if q[3:5] == b'10' else [pfeiffer_reply(p, q, '000000')])
        with self.assertRaisesRegex(RuntimeError, 'readback'):
            port.write_parameter(1, 10, 0, True)
        self.assertEqual(sum(q[3:5] == b'10' for q in port.serial.writes), 1)

    def test_error_reset_checks_result_instead_of_latching_action(self):
        port = self.port(lambda p, q: [q] if q[3:5] == b'10' else [pfeiffer_reply(p, q, 'Err000')])
        self.assertEqual(port.write_parameter(1, 9, 0, True), 'Device reports no active error')
        self.assertEqual(port.serial.writes[-1][5:8], b'303')

    def test_error_reset_with_remaining_fault_is_not_confirmed(self):
        port = self.port(lambda p, q: [q] if q[3:5] == b'10' else [pfeiffer_reply(p, q, 'Err001')])
        with self.assertRaisesRegex(RuntimeError, 'Error reset not confirmed'):
            port.write_parameter(1, 9, 0, True)


class ControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = appmod.QApplication.instance() or appmod.QApplication([])

    def setUp(self):
        helpers.ControllerTests.setUp(self)

    def pump(self):
        return helpers.ControllerTests.setup_pump(self)

    def poll(self, entries):
        future = Future()
        future.set_result([(p, ok, v, time.monotonic()) for p, ok, v in entries])
        self.window._rs485_poll_future = future
        with patch.object(self.window, '_submit_rs485_poll'):
            self.window.update_measurements()

    def dialog(self):
        d = appmod.SettingsDialog(self.window)
        self.addCleanup(d.close)
        return d

    def test_five_misses_disconnect_but_four_keep_cached_display(self):
        s = self.pump()
        for miss in range(1, 6):
            self.poll([(398, False, 'No response')])
            if miss < 5:
                self.assertTrue(s.rs485_connected)
                self.assertEqual(s.status, MeasurementStatus.CACHED)
                self.assertEqual(s.current_value, 49000)
                self.assertEqual(self.window._standard_channel_record(s)['ch2_primary_value'], '')
            else:
                self.assertFalse(s.rs485_connected)
                self.assertFalse(s.pump_values)
                self.assertTrue(math.isnan(s.current_value))

    def test_cached_primary_does_not_invalidate_fresh_secondary_alarm(self):
        s = self.pump()
        s.alarm_enabled = True
        s.alarm_delay_seconds = 0
        s.pump_alarm_on_error = True
        self.poll([(398, False, 'No response'), (316, True, 95), (303, True, 'Err000')])
        self.assertEqual(s.status, MeasurementStatus.CACHED)
        self.assertEqual(s.connection_status, appmod.ConnectionStatus.CONNECTED)
        self.assertIsNone(s.active_alarm_kind)

    def test_failed_alarm_parameter_is_retained_only_for_display(self):
        s = self.pump()
        s.alarm_enabled = True
        s.alarm_delay_seconds = 0
        self.poll([(398, True, 49200), (316, False, 'No response')])
        self.assertEqual(s.pump_values[316], 95)
        self.assertEqual(s.status, MeasurementStatus.OK)
        self.assertEqual(s.active_alarm_kind, AlarmKind.ERROR)
        self.assertIn('STALE', s.active_alarm_text)
        self.assertIn('CACHED', self.window.panels[1].info_values[0].text())
        self.assertEqual(self.window._standard_channel_record(s)['ch2_secondary1_value'], '')

    def test_old_secondary_expires_for_alarm_before_display_cache(self):
        s = self.pump()
        s.alarm_enabled = True
        s.alarm_delay_seconds = 0
        s.pump_value_times[316] = time.monotonic() - 3
        self.poll([(398, True, 49000), (303, True, 'Err000')])
        self.assertEqual(s.pump_values[316], 95)
        self.assertEqual(s.active_alarm_kind, AlarmKind.ERROR)

    def test_success_restores_parameter_freshness(self):
        s = self.pump()
        s.pump_value_failures.add(316)
        self.poll([(398, True, 49000), (316, True, 105)])
        self.assertTrue(s.rs485_value_fresh(316))
        self.assertEqual(s.pump_values[316], 105)

    def test_unavailable_fault_register_is_not_no_fault(self):
        s = self.pump()
        s.alarm_enabled = True
        s.alarm_delay_seconds = 0
        self.poll([(398, True, 49000), (303, False, 'No response')])
        self.assertIn('FAULT STATUS', s.active_alarm_text)
        self.assertEqual(s.active_alarm_kind, AlarmKind.ERROR)

    def test_mode_change_cancels_queued_dashboard_command(self):
        s = self.pump()
        entered, release = threading.Event(), threading.Event()
        def blocker():
            entered.set()
            release.wait(2)
        self.window.rs485_worker.submit(blocker)
        self.assertTrue(entered.wait(1))
        operation = Mock()
        self.window._queue_rs485_command(s, 'Start', 'P010', 1, operation)
        pending = self.window._rs485_command_future
        try:
            s.channel_mode = ChannelMode.VACUUM_GAUGE
            self.window.configure_channel_interfaces([ChannelMode.VACUUM_GAUGE, ChannelMode.RS485_DEVICE])
        finally:
            release.set()
        self.window.rs485_worker.submit(lambda: None).result(2)
        self.assertTrue(pending.cancelled())
        operation.assert_not_called()

    def test_disabled_invalid_calibration_fields_do_not_modify_points(self):
        widget = self.dialog().channel_widgets[0]
        before = widget.channel.to_config()
        widget.analog_cal_enable.setChecked(True)
        widget.analog_cal_m1_edit.setText('')
        widget.analog_cal_enable.setChecked(False)
        self.assertTrue(widget.validate()[0])
        widget.apply_to_channel()
        self.assertEqual(widget.channel.analog_cal_measured_v1, before['analog_cal_measured_v1'])

    def test_calibration_is_locked_during_recording_and_metadata_saved(self):
        with patch.object(appmod.TouchKeyboardDialog, 'get_text', return_value=('test', True)) as name_dialog:
            self.window.toggle_recording(True)
        name_dialog.assert_called_once()
        self.assertTrue(self.window.recording)
        d = self.dialog()
        for widget in d.channel_widgets:
            self.assertFalse(widget.analog_cal_section.isEnabled())
            self.assertFalse(widget.analog_cal_enable.isEnabled())
        metadata = Path(self.window.csv_file.name).with_suffix('.metadata.json')
        data = json.loads(metadata.read_text())
        self.assertEqual(data['software_version'], appmod.SOFTWARE_VERSION)
        self.assertIn('analog_calibration_enabled', data['channels'][0])

    def test_capture_averages_unique_fresh_samples(self):
        widget = self.dialog().channel_widgets[0]
        widget.analog_cal_enable.setChecked(True)
        widget._capture_point = 1
        widget._capture_samples = []
        widget._capture_timestamp = None
        widget._capture_start = 0
        widget._capture_deadline = 100
        reader = Mock()
        values = [(1, 1), (1, 1), (3, 2), (5, 3)]
        reader.get_snapshot.side_effect = [((v / self.window.divider_multiplier,) * 4, stamp) for v, stamp in values]
        self.window.source = Mock(reader=reader)
        for now in (50, 51, 52, 101):
            with patch.object(appmod.time, 'monotonic', return_value=now):
                widget._capture_analog_sample()
        self.assertEqual(float(widget.analog_cal_m1_edit.text()), 3)
        self.assertIn('3 fresh samples', widget.analog_capture_result.text())
        self.assertIn('2000.000 mV', widget.analog_capture_result.text())

    def test_calibration_cannot_disguise_raw_overvoltage(self):
        s = self.window.channels[0]
        s.channel_mode = ChannelMode.CUSTOM_ANALOG
        s.analog_calibration_enabled = True
        s.analog_cal_reference_v2 = 1
        self.window.source.read_adc_voltage = Mock(return_value=12 / self.window.divider_multiplier)
        self.window.update_measurements()
        self.assertEqual(s.status, MeasurementStatus.CUSTOM_INPUT_RANGE)
        self.assertTrue(math.isnan(s.current_value))

    def test_calibration_applies_to_both_channels_before_sensor_mapping(self):
        for s in self.window.channels:
            s.channel_mode = ChannelMode.CUSTOM_ANALOG
            s.analog_calibration_enabled = True
            s.analog_cal_measured_v1 = 1.02
            s.analog_cal_reference_v1 = 1
            s.analog_cal_measured_v2 = 9.05
            s.analog_cal_reference_v2 = 9
        self.window.source.read_adc_voltage = lambda ch: (1.02, 9.05, 0, 0)[ch] / self.window.divider_multiplier
        self.window.update_measurements()
        self.assertAlmostEqual(self.window.channels[0].sensor_voltage, 1)
        self.assertAlmostEqual(self.window.channels[1].sensor_voltage, 9)


class FileTests(unittest.TestCase):
    def test_semantically_invalid_primary_uses_backup(self):
        for invalid in ({'channels': [None]}, {'sample_interval_ms': 0}, {'fan_on_c': float('nan')},
                        {'channels': [{'analog_cal_measured_v1': 'bad'}]}):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as folder:
                p = Path(folder)
                (p / 'config.json').write_text(json.dumps(invalid))
                (p / 'backup.json').write_text(json.dumps({'display_mode': 'both'}))
                _, source = load_config_with_backup(p / 'config.json', p / 'backup.json')
                self.assertEqual(source, 'backup')

    def test_export_includes_recording_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder)
            source = p / 'test.csv'
            source.write_text('header\n')
            source.with_suffix('.metadata.json').write_text('{"calibration": true}')
            destination = p / 'export'
            destination.mkdir()
            out = export_recording(source, destination)
            self.assertEqual(out.with_suffix('.metadata.json').read_text(), '{"calibration": true}')
