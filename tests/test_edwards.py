from __future__ import annotations
import csv
import io
import threading
import time
import unittest
from unittest.mock import Mock, patch
import test_reliability as helpers
import main
from edwards_protocol import EdwardsSerial, PROTOCOL, PARAMETERS, WRITE_RANGES, decode_query, status_text
from edwards_ui import EdwardsControlDialog, DETAILS
from runtime_state import ChannelMode, MeasurementStatus, AlarmKind


class ProtocolTests(unittest.TestCase):
    def test_single_and_multidrop_wire_format(self):
        self.assertEqual(EdwardsSerial.request(0, 'V802'), b'?V802\r')
        self.assertEqual(EdwardsSerial.request(7, 'C802', 1), b'#7:0!C802 1\r')
        self.assertEqual(EdwardsSerial.request(0, 'S0'), b'?S0\r')
        self.assertIsNone(EdwardsSerial.response(b'#0:7*C802 0\r',7,'C802',True))

    def test_wrong_node_and_object_are_rejected(self):
        for reply in [b'#0:8*C802 0\r',b'#1:7*C802 0\r',b'#0:7*C803 0\r',b'*C802 0\r']:
            with self.assertRaises(ValueError):EdwardsSerial.response(reply,7,'C802',True)

    def test_successful_query_must_contain_data(self):
        with self.assertRaises(ValueError):EdwardsSerial.response(b'*V802 0\r',0,'V802')

    def test_pump_error_is_not_acknowledgement(self):
        for code in range(1,6):
            with self.assertRaisesRegex(ValueError,f'error {code}'):
                EdwardsSerial.response(f'*C802 {code}\r',0,'C802',True)

    def test_no_wildcard_or_out_of_range_writes(self):
        for node in [-1,99,255,True]:
            with self.assertRaises(ValueError):EdwardsSerial.request(node,'C802',1)
        for obj,(low,high) in WRITE_RANGES.items():
            for value in (low-1,high+1,1.5,'1'):
                with self.assertRaises(ValueError):EdwardsSerial.request(0,obj,value)
        with self.assertRaises(ValueError):EdwardsSerial.request(0,'C999',1)

    def test_all_documented_writes(self):
        for obj,(low,high) in WRITE_RANGES.items():
            self.assertEqual(EdwardsSerial.request(0,obj,low),f'!{obj} {low}\r'.encode())
            self.assertEqual(EdwardsSerial.request(2,obj,high),f'#2:0!{obj} {high}\r'.encode())

    def test_motor_telemetry_and_hex_registers(self):
        fields=EdwardsSerial.response(b'=V802 30;044A;0080;0040;2000\r',0,'V802')
        self.assertEqual(fields,[30,0x44a,128,64,8192])
        text=status_text({829:fields[1],830:fields[2],828:fields[3],827:fields[4]})
        self.assertIn('Control: serial',text)
        self.assertIn('Serial-enable interlock',text)

    def test_temperature_sentinel_and_scales(self):
        driver=EdwardsSerial(None,simulation=True)
        results={p:(ok,value) for p,ok,value,_ in driver.read_parameters(0,[808,809,919,909])}
        self.assertFalse(results[808][0])
        self.assertEqual(results[908],(True,42))
        self.assertEqual(results[809],(True,325.0))
        self.assertAlmostEqual(results[909][1],1.2)
        self.assertEqual(results[919],(True,235.0))

    def test_malformed_frames_rejected(self):
        for data in ['30;FFFF', '30;FFFF;ZZZZ;0000;0000', '30;FFFF;0000;0000;0000;0']:
            with self.assertRaises(ValueError):decode_query('V802',data)
        with self.assertRaises(ValueError):EdwardsSerial.response(b'=V810 20',0,'V810')
        with self.assertRaises(ValueError):decode_query('V809','123;1;NaN')

    def test_query_group_deduplication(self):
        simulator=EdwardsSerial(None,simulation=True)
        exchange=Mock(side_effect=lambda request:simulator._simulate(0,request.decode()[1:5]))
        driver=EdwardsSerial(exchange)
        driver.read_parameters(0,[802,902,827,829])
        self.assertEqual(exchange.call_count,1)

    def test_read_only_query_retries_clipped_real_world_reply(self):
        exchange=Mock(side_effect=[
            b' nXDS;D37479651A;30\r',
            b'=S801 nXDS;D37479651A;30\r',
        ])
        driver=EdwardsSerial(exchange)
        with patch('edwards_protocol.time.sleep', return_value=None):
            identity=driver.query(0,'S801')
        self.assertEqual(identity[0],'nXDS')
        self.assertEqual(exchange.call_count,2)

    def test_read_only_query_retries_non_ascii_reply(self):
        exchange=Mock(side_effect=[
            b'\xe6\xc3#\x9b\xdbFmvFv\x96fV\x16\x16m6\x06\xd6\xfc',
            b'=S800 0\r',
        ])
        driver=EdwardsSerial(exchange)
        with patch('edwards_protocol.time.sleep', return_value=None):
            self.assertEqual(driver.query(0,'S800'),[0])
        self.assertEqual(exchange.call_count,2)

    def test_no_resend_after_lost_ack(self):
        exchange=Mock(return_value=b'')
        driver=EdwardsSerial(exchange)
        with self.assertRaisesRegex(RuntimeError,'not confirmed'):driver.write(0,'C802',1)
        exchange.assert_called_once_with(b'!C802 1\r')

    def test_discovery_is_read_only_and_rejects_other_manufacturers(self):
        driver=EdwardsSerial(None,simulation=True)
        with patch.object(driver,'write') as write:
            self.assertEqual(driver.scan(),(0,'nXDS15i'))
            driver.read_parameters(0,list(PARAMETERS))
            write.assert_not_called()
        driver=EdwardsSerial(lambda request:b'=S801 OTHER;D12345678 A;30\r')
        self.assertFalse(driver.probe(0)[0])

    def test_cancel_scan(self):
        driver=EdwardsSerial(None,simulation=True)
        event=threading.Event();event.set()
        with patch.object(driver,'probe') as probe:
            self.assertIsNone(driver.scan(cancel=event)[0]);probe.assert_not_called()

    def test_simulated_command_state_and_node_change(self):
        driver=EdwardsSerial(None,simulation=True)
        driver.write(0,'C802',1);self.assertEqual(driver.query(0,'V802')[0],30)
        driver.write(0,'C805',80);driver.write(0,'C803',1)
        self.assertEqual(driver.query(0,'V802')[0],24)
        self.assertEqual(driver.sim_settings['S805'],70)
        driver.write(0,'S805',90);self.assertEqual(driver.sim_settings['S805'],90)
        driver.write(0,'S800',7)
        self.assertEqual(driver.probe(7),(True,'nXDS15i'))
        self.assertFalse(driver.probe(0)[0])
        driver.write(7,'C802',0);self.assertEqual(driver.query(7,'V802')[0],0)
        driver.write(7,'C821',1);self.assertTrue(driver.probe(0)[0])

    def test_every_information_object_decodes(self):
        driver=EdwardsSerial(None,simulation=True)
        for obj in DETAILS:self.assertIsNotNone(driver.query(0,obj))


class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=main.QApplication.instance() or main.QApplication([])

    def setUp(self):
        helpers.ControllerTests.setUp(self)

    def connect_edwards(self):
        w=self.window;s=w.channels[1]
        old=[c.channel_mode for c in w.channels]
        s.channel_mode=ChannelMode.RS485_DEVICE;s.rs485_protocol=PROTOCOL
        s.pump_primary_param=802;s.pump_secondary_params=[919,909,908];s.pump_alarm_parameter=908
        s.rs485_address_mode='manual';s.rs485_manual_address=0
        w.configure_channel_interfaces(old)
        w._rs485_scan_future.result(timeout=1)
        w.update_measurements()
        if w._rs485_poll_future:w._rs485_poll_future.result(timeout=1)
        w.update_measurements()
        return s

    def test_connection_at_zero_and_valid_telemetry(self):
        s=self.connect_edwards()
        self.assertTrue(s.rs485_connected);self.assertEqual(s.rs485_address,0)
        self.assertEqual(s.status,MeasurementStatus.OK);self.assertEqual(s.current_value,0)
        self.assertEqual(s.pump_error_code,'0')
        self.assertEqual(s.to_config()['rs485_protocol'],PROTOCOL)
        restored=main.ChannelState(1,self.window.sensor_profiles,s.to_config())
        self.assertEqual(restored.rs485_address,0)

    def test_edwards_options_do_not_offer_pfeiffer_parameters(self):
        dialog=main.SettingsDialog(self.window);self.addCleanup(dialog.close)
        widget=dialog.channel_widgets[1]
        widget.protocol_combo.setCurrentIndex(widget.protocol_combo.findData(PROTOCOL))
        self.assertEqual(widget.primary_combo.currentData(),902)
        self.assertEqual([c.currentData() for c in widget.secondary_combos],[919,909,808])
        self.assertEqual(widget.manual_address_edit.text(),'0')
        self.assertEqual(widget.channel.rs485_protocol,'pfeiffer_vacuum')

    def test_stale_pfeiffer_dashboard_values_are_normalized_for_edwards(self):
        s = self.window.channels[1]
        s.rs485_protocol = PROTOCOL
        s.rs485_profile_key = "Edwards"
        s.pump_primary_param = 398
        s.pump_secondary_params = [316, 310, 346]
        self.window.normalize_rs485_dashboard_selection(s)
        self.assertEqual(s.pump_primary_param, 902)
        self.assertEqual(s.pump_secondary_params, [919, 909, 808])

    def test_stale_edwards_dashboard_values_are_normalized_for_pfeiffer(self):
        s = self.window.channels[1]
        s.rs485_protocol = "pfeiffer_vacuum"
        s.rs485_profile_key = "TC400"
        s.pump_primary_param = 902
        s.pump_secondary_params = [919, 909, 808]
        self.window.normalize_rs485_dashboard_selection(s)
        self.assertEqual(s.pump_primary_param, 398)
        self.assertEqual(s.pump_secondary_params, [316, 310, 346])

    def test_fault_register_drives_alarm(self):
        s=self.connect_edwards();s.alarm_enabled=True;s.alarm_delay_seconds=0
        self.window.edwards_port.sim_fault=8192
        for _ in range(2):
            self.window._rs485_poll_future.result(timeout=1);self.window.update_measurements()
        self.assertEqual(s.alarm_runtime.condition.kind,AlarmKind.ERROR)
        self.assertIn('EDWARDS',s.active_alarm_text)

    def make_dialog(self):
        self.connect_edwards()
        d=EdwardsControlDialog(self.window);d.timer.stop();self.addCleanup(d.close)
        return d

    def finish_command(self,d):
        d.command[2].result(timeout=1);d.tick()
        if d.pending:
            d.pending[1].result(timeout=1);d.tick()

    def test_dialog_reads_settings_without_writes(self):
        d=self.make_dialog()
        with patch.object(self.window.edwards_port,'write') as write:
            for _ in range(len(DETAILS)+1):
                if d.pending:d.pending[1].result(timeout=1)
                d.tick()
            write.assert_not_called()
        self.assertEqual(d.standby.value(),70);self.assertTrue(d.standby.isEnabled())
        self.assertIn('Not used',d.details.toPlainText())

    def test_explicit_start_standby_stop(self):
        d=self.make_dialog();driver=self.window.edwards_port
        for obj,value in [('C802',1),('C805',80),('C803',1),('C802',0)]:
            d.send(obj,value);self.finish_command(d)
        self.assertFalse(driver.sim_running);self.assertEqual(driver.sim_speed,80)
        self.assertEqual(driver.sim_settings['S805'],70)

    def test_command_is_recorded_as_event(self):
        d=self.make_dialog();w=self.window
        w.recording=True;w.record_start=time.monotonic();w.csv_file=io.StringIO()
        w.csv_writer=csv.writer(w.csv_file);w.recording_keys=['record_type','event_kind','event_text']
        d.send('C802',1);self.finish_command(d)
        self.assertIn('COMMAND,C802',w.csv_file.getvalue())

    def test_cancelled_connection_prevents_command(self):
        d=self.make_dialog();d.cancel.set()
        with patch.object(d.driver,'write') as write:
            d.send('C802',1);write.assert_not_called()
        self.assertIsNone(d.command)

    def test_node_change_reconnects(self):
        d=self.make_dialog()
        d.send('S800',7);self.finish_command(d)
        w=self.window
        w._rs485_scan_future.result(timeout=1);w.update_measurements()
        self.assertEqual(w.channels[1].rs485_address,7)
        self.assertFalse(d.connected())

    def test_maintenance_cancellation_does_not_write(self):
        d=self.make_dialog()
        with patch.object(main.QMessageBox,'question',return_value=main.QMessageBox.StandardButton.Cancel),patch.object(d.driver,'write') as write:
            d.send('C815',1,'Confirm service reset?');write.assert_not_called()
        self.assertIsNone(d.command)

    def test_unused_primary_does_not_disconnect_pump(self):
        s=self.connect_edwards();w=self.window
        s.pump_primary_param=808
        w._rs485_poll_future.result(timeout=1)
        w._rs485_poll_future=None
        for _ in range(2):
            w.update_measurements()
            if w._rs485_poll_future:w._rs485_poll_future.result(timeout=1)
        w.update_measurements()
        self.assertTrue(s.rs485_connected)
        self.assertNotEqual(s.status,MeasurementStatus.OK)
        self.assertNotIn(808,s.pump_values)

    def test_start_during_initial_reads_resumes_settings_queries(self):
        d=self.make_dialog()
        d.send('C802',1);self.finish_command(d)
        for _ in range(len(DETAILS)+2):
            if d.pending:d.pending[1].result(timeout=1)
            d.tick()
        self.assertEqual(d.standby.value(),70)
        self.assertEqual(d.normal.value(),80)
        self.assertTrue(d.standby.isEnabled())

    def test_temporary_target_is_not_replaced_by_stored_value(self):
        d=self.make_dialog()
        for _ in range(len(DETAILS)+1):
            if d.pending:d.pending[1].result(timeout=1)
            d.tick()
        d.send('C805',85);self.finish_command(d)
        self.assertEqual(d.standby.value(),85)
        self.assertEqual(d.driver.sim_settings['S805'],70)

    def test_pfeiffer_fallback_stays_pfeiffer(self):
        self.assertEqual(self.window.rs485_fallback_profile().key,'TC400')
