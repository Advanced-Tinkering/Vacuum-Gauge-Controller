"""Behavior tests using the real controller and fake hardware (no PCB needed)."""
from __future__ import annotations

import csv
import io
import math
import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import Future
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import main as appmod
from io_runtime import IOWorker, LatestReader
from recording_schema import DIAGNOSTIC_CHANNEL_FIELDS, channel_diagnostic_values
from runtime_state import AlarmCondition, AlarmDelay, AlarmKind, ChannelMode, MeasurementStatus


def frame(raw=30000, error=0, sensor_type=10, status=2, firmware=20):
    data = [7, 5, status, error, raw // 256, raw % 256, firmware, sensor_type]
    return bytes(data + [sum(data[1:8]) & 255])


class FakeSerial:
    is_open = True

    def __init__(self, data=b""):
        self.data = data

    @property
    def in_waiting(self):
        return len(self.data)

    def read(self, count):
        result, self.data = self.data[:count], self.data[count:]
        return result

    def close(self):
        self.is_open = False


class SerialTests(unittest.TestCase):
    def port(self, data):
        port = appmod.SerialGaugePort(0, "fake")
        port.serial = FakeSerial(data)
        return port

    def test_latest_frame_and_junk_resynchronization(self):
        port = self.port(b"junk" + frame(30000) + frame(34000) + frame(38000))
        self.assertEqual(port.poll()["pressure_mbar"], 0.001)
        self.assertEqual(port.buffer, b"")

    def test_timeout_and_recovery(self):
        port = self.port(frame())
        with patch.object(appmod.time, "monotonic", return_value=10):
            self.assertIsNotNone(port.poll())
        with patch.object(appmod.time, "monotonic", return_value=12):
            self.assertIsNone(port.poll())
            port.serial.data = frame(34000)
            self.assertEqual(port.poll()["pressure_mbar"], 0.0001)

    def test_partial_frame(self):
        port = self.port(frame()[:4])
        self.assertIsNone(port.poll())
        port.serial.data = frame()[4:]
        self.assertIsNotNone(port.poll())

    def test_close_invalidates_cache(self):
        port = self.port(frame())
        port.poll()
        port.close()
        self.assertIsNone(port.last_frame)

    def test_read_exception_closes_port(self):
        port = self.port(frame())
        serial = port.serial
        serial.read = Mock(side_effect=OSError("disconnected"))
        self.assertIsNone(port.poll())
        self.assertFalse(serial.is_open)
        self.assertIsNone(port.serial)

    def test_warning_is_separate_from_fault(self):
        warning = appmod.InficonFrameParser.parse(frame(error=0x50))
        self.assertFalse(warning["errors"])
        self.assertTrue(warning["warnings"])
        self.assertTrue(appmod.InficonFrameParser.parse(frame(error=0x90))["errors"])


    def test_bpg402_real_frame_from_hardware(self):
        # Captured from BPG402-S PN 353-570 on the Raspberry Pi.
        raw_frame = bytes.fromhex("07 05 41 00 9e be 16 0c c4")
        parsed = appmod.InficonFrameParser.parse(raw_frame)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["sensor_name"], "BPG402-S")
        self.assertEqual(parsed["sensor_type"], 12)
        self.assertEqual(parsed["native_unit"], "mbar")
        self.assertEqual(parsed["active_filament"], 2)
        self.assertFalse(parsed["errors"])
        self.assertAlmostEqual(parsed["firmware"], 1.1, places=6)
        self.assertAlmostEqual(parsed["pressure_mbar"], 4.5657e-3, delta=2e-7)

    def test_bpg402_error_bits(self):
        parsed = appmod.InficonFrameParser.parse(frame(sensor_type=12, error=0xB4))
        self.assertIn("Pirani error", parsed["errors"])
        self.assertIn("Hot-cathode error", parsed["errors"])
        self.assertIn("Electronics / EEPROM error", parsed["errors"])
        self.assertTrue(parsed["warnings"])

    def test_rs485_rejects_wrong_length_even_with_correct_checksum(self):
        port = appmod.PfeifferVacuumRS485Port("fake", simulation=True)
        payload = "0011039809000123"
        port._exchange = lambda *args: payload + f"{port.checksum(payload):03d}\r"
        self.assertFalse(port.query_raw(1, 398)[0])

    def test_scan_cancelled_before_any_transaction(self):
        port = appmod.PfeifferVacuumRS485Port("fake", simulation=True)
        port.probe = Mock()
        cancel = threading.Event()
        cancel.set()
        self.assertIsNone(port.scan(cancel=cancel)[0])
        port.probe.assert_not_called()


class ControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = appmod.QApplication.instance() or appmod.QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for target, value in [
            ("RECORDINGS_DIR", Path(self.temp.name)),
        ]:
            p = patch.object(appmod, target, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(appmod.GaugeController, "load_config", return_value={"input_mode": "simulation"})
        p.start()
        self.addCleanup(p.stop)
        p = patch.object(appmod.GaugeController, "save_settings")
        p.start()
        self.addCleanup(p.stop)
        self.window = appmod.GaugeController()
        self.addCleanup(self.window.close)
        for timer in [self.window.timer, self.window.environment_timer, self.window.graph_render_timer]:
            timer.stop()
        self.window.rs485_worker.submit(lambda: None).result(timeout=1)

    def diagnostic(self, state):
        return dict(zip(DIAGNOSTIC_CHANNEL_FIELDS,
                        channel_diagnostic_values(state, lambda *a: {})))

    def test_fault_frame_never_becomes_valid_measurement(self):
        w = self.window
        state = w.channels[0]
        state.measurement_source = "rs232"
        state.sensor = w.sensor_profiles["BPG402-S"]
        state.alarm_enabled = True
        state.alarm_delay_seconds = 0
        port = appmod.SerialGaugePort(0, "fake")
        port.serial = FakeSerial(frame(error=0x90))
        w.serial_ports[0] = port
        w.update_measurements()
        self.assertEqual(state.status, MeasurementStatus.ERROR)
        self.assertTrue(math.isnan(state.current_value))
        self.assertEqual(state.alarm_runtime.condition.kind, AlarmKind.ERROR)
        self.assertEqual(self.diagnostic(state)["primary_value"], "")

    def test_valid_then_missing_does_not_repeat_diagnostic_value(self):
        w = self.window
        w.update_measurements()
        state = w.channels[0]
        self.assertEqual(state.status, MeasurementStatus.OK)
        w.source.read_adc_voltage = Mock(side_effect=OSError("missing ADC"))
        with patch.object(appmod.logger, "exception"):
            w.update_measurements()
        self.assertFalse(state.last_valid)
        self.assertEqual(self.diagnostic(state)["primary_value"], "")
        self.assertEqual(w._standard_channel_record(state)["ch1_primary_value"], "")

    def test_repeated_error_is_rate_limited(self):
        w = self.window
        w.source.read_adc_voltage = Mock(side_effect=OSError("missing ADC"))
        with patch.object(appmod.logger, "exception") as log:
            w.update_measurements()
            w.update_measurements()
            self.assertEqual(log.call_count, 2)  # once per channel, not per cycle

    def setup_pump(self):
        w = self.window
        state = w.channels[1]
        state.channel_mode = ChannelMode.RS485_DEVICE
        state.rs485_connected = True
        state.rs485_address = 1
        state.rs485_device_name = "TC_400"
        state.rs485_profile_key = next(iter(w.rs485_profiles))
        state.current_value = 49000
        state.status = MeasurementStatus.OK
        state.pump_values = {398: 49000, 316: 95, 303: "Err000"}
        state.pump_value_times = {p: time.monotonic() for p in state.pump_values}
        return state

    def test_primary_timeout_keeps_display_but_marks_cached(self):
        w = self.window
        state = self.setup_pump()
        future = Future()
        future.set_result([(398, False, "No response", time.monotonic())])
        w._rs485_poll_future = future
        w.update_measurements()
        self.assertEqual(state.status, MeasurementStatus.CACHED)
        self.assertTrue(state.rs485_connected)
        self.assertEqual(state.current_value, 49000)
        self.assertFalse(state.last_valid)
        self.assertEqual(self.diagnostic(state)["primary_value"], "")
        self.assertIn("CACHED", w.panels[1].details_label.text())

    def test_secondary_failure_preserves_display_but_invalidates_alarm(self):
        w = self.window
        state = self.setup_pump()
        state.alarm_enabled = True
        state.alarm_delay_seconds = 0
        future = Future()
        future.set_result([(398, True, 49200, time.monotonic()),
                           (316, False, "No response", time.monotonic())])
        w._rs485_poll_future = future
        w.update_measurements()
        self.assertEqual(state.pump_values[316], 95)
        self.assertFalse(state.rs485_value_fresh(316))
        self.assertEqual(state.alarm_runtime.condition.kind, AlarmKind.ERROR)

    def test_mode_switch_cancels_scan_and_discards_result(self):
        w = self.window
        state = w.channels[1]
        state.channel_mode = ChannelMode.RS485_DEVICE
        entered = threading.Event()
        release = threading.Event()
        def scan(*args, **kwargs):
            entered.set()
            release.wait(1)
            return 1, "TC_400"
        with patch.object(w.rs485_port, "scan", side_effect=scan):
            w.request_rs485_scan()
            old_future = w._rs485_scan_future
            self.assertTrue(entered.wait(1))
            old_cancel = w._rs485_scan_cancel
            state.channel_mode = ChannelMode.VACUUM_GAUGE
            w.configure_channel_interfaces([ChannelMode.VACUUM_GAUGE, ChannelMode.RS485_DEVICE])
            self.assertTrue(old_cancel.is_set())
            self.assertIsNone(w._rs485_scan_future)
            release.set()
            old_future.result(timeout=1)
            w._rs485_release_future.result(timeout=1)
        self.assertFalse(state.rs485_connected)
        self.assertFalse(state.rs485_scanning)

    def test_serial_control_waits_for_rs485_release(self):
        w = self.window
        w._rs485_release_future = Future()
        with patch.object(w.serial_ports[1], "send") as send:
            self.assertFalse(w.serial_command(1, "degas_on")[0])
            send.assert_not_called()

    def test_missing_temperature_turns_auto_fan_on(self):
        w = self.window
        w.current_temperature_c = None
        w.fan_auto = True
        w.fan_output.set(False)
        w.update_fan_control()
        self.assertTrue(w.fan_output.state)
        w.fan_auto = False
        w.fan_manual_on = False
        w.update_fan_control()
        self.assertFalse(w.fan_output.state)

    def test_alarm_hysteresis_and_disable(self):
        w = self.window
        state = w.channels[0]
        state.alarm_enabled = True
        state.upper_alarm_enabled = True
        state.upper_alarm_mbar = 100
        state.alarm_delay_seconds = 0
        state.alarm_hysteresis_percent = 2
        state.unit = "mbar"
        for value, expected in [(101, AlarmKind.HIGH), (99, AlarmKind.HIGH), (97, None)]:
            state.corrected = value
            state.status = MeasurementStatus.OK
            w._evaluate_alarm(state)
            w._finalize_measurement_alarm(state)
            state.observe_alarm_transition()
            self.assertEqual(state.active_alarm_kind, expected)
        state.alarm_enabled = False
        state.status = MeasurementStatus.ERROR
        w._finalize_measurement_alarm(state)
        state.observe_alarm_transition()
        self.assertIsNone(state.alarm_runtime.condition)

    def start_recording(self, mode="diagnostic"):
        w = self.window
        w.recording_mode = mode
        with patch.object(appmod.TouchKeyboardDialog, "get_text", return_value=("test", True)) as name_dialog:
            w.toggle_recording(True)
        name_dialog.assert_called_once()
        self.assertTrue(w.recording)
        return Path(w.csv_file.name)

    def test_recording_options_frozen_and_invalid_values_blank(self):
        w = self.window
        path = self.start_recording()
        w.recording_mode = "standard"  # mutation cannot change active session format
        w.update_measurements()
        w.source.read_adc_voltage = Mock(side_effect=OSError("missing ADC"))
        with patch.object(appmod.logger, "exception"):
            w.update_measurements()
        w.stop_recording()
        with path.open() as handle:
            rows = list(csv.reader(handle, delimiter=";"))
        # Headers are friendly, but internal order is fixed including event fields.
        header = rows[0]
        index = header.index(w._friendly_diagnostic_header("ch1_primary_value"))
        unit = header.index(w._friendly_diagnostic_header("ch1_primary_unit"))
        self.assertNotEqual(rows[1][index], "")
        self.assertNotEqual(rows[1][unit], "")
        self.assertEqual(rows[2][index], "")
        self.assertTrue(all(len(row) == len(header) for row in rows))

    def test_recording_settings_locked(self):
        self.start_recording()
        dialog = appmod.SettingsDialog(self.window)
        self.addCleanup(dialog.close)
        self.assertFalse(dialog.recording_mode_combo.isEnabled())
        self.assertTrue(all(not widget.isEnabled() for widget in dialog.record_option_widgets))
        self.assertFalse(dialog.channel_widgets[0].measurement_section.isEnabled())

    def test_write_failure_stops_recording_and_releases_file(self):
        w = self.window
        self.start_recording()
        handle = w.csv_file
        w.csv_writer = Mock()
        w.csv_writer.writerow.side_effect = OSError("disk full")
        with patch.object(appmod.QTimer, "singleShot") as notification:
            w._write_record_dict({})
            notification.assert_called_once()
        self.assertFalse(w.recording)
        self.assertIsNone(w.csv_writer)
        self.assertIsNone(w.csv_file)
        self.assertTrue(handle.closed)
        self.assertIn("disk full", w.recording_error)

    def test_flush_failure_still_closes_and_resets(self):
        w = self.window
        w.csv_file = Mock()
        handle = w.csv_file
        handle.flush.side_effect = OSError("disk full")
        w.recording = True
        with patch.object(appmod.QTimer, "singleShot"):
            w.stop_recording()
        handle.close.assert_called_once()
        self.assertFalse(w.recording)
        self.assertIsNone(w.csv_file)


class WorkerTests(unittest.TestCase):
    def test_alarm_delay_filters_short_excursion(self):
        alarm = AlarmDelay()
        high = AlarmCondition("high", "High")
        self.assertIsNone(alarm.update(high, 0.5, now=0))
        self.assertIsNone(alarm.update(None, 0.5, now=0.1))
        self.assertIsNone(alarm.update(high, 0.5, now=1))
        self.assertEqual(alarm.update(high, 0.5, now=1.5), high)

    def test_worker_serializes_transactions_and_cleanup(self):
        worker = IOWorker("test-worker")
        calls = []
        worker.submit(calls.append, "transaction")
        worker.close(lambda: calls.append("closed"))
        worker.join()
        self.assertEqual(calls, ["transaction", "closed"])

    def test_reader_retries_after_initialization_failure(self):
        recovered = threading.Event()
        calls = []
        def read():
            calls.append(True)
            if len(calls) == 1:
                raise OSError("temporary init failure")
            recovered.set()
            return (1, 2, 3, 4)
        cleanup = Mock()
        reader = LatestReader(read, cleanup, interval=0.01, retry_interval=0.01)
        self.addCleanup(reader.close)
        self.assertTrue(recovered.wait(1))
        # Wait for publication under the reader lock without assuming scheduling.
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            try:
                self.assertEqual(reader.get(), (1, 2, 3, 4))
                break
            except RuntimeError:
                threading.Event().wait(0.001)
        else:
            self.fail("Reader did not publish the recovered sample")
        cleanup.assert_called()

    def test_reader_rejects_stale_sample(self):
        ready = threading.Event()
        reader = LatestReader(lambda: (ready.set(), 42)[1], lambda: None, interval=10)
        self.addCleanup(reader.close)
        self.assertTrue(ready.wait(1))
        with reader._lock:
            reader._timestamp = time.monotonic() - 10
        with self.assertRaises(RuntimeError):
            reader.get(max_age=1)


if __name__ == "__main__":
    unittest.main()
