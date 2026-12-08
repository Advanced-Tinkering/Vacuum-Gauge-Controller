from __future__ import annotations

import unittest
from pathlib import Path

from recording_helpers import recording_pressure_table

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "main.py").read_text(encoding="utf-8")


class V77FixTests(unittest.TestCase):
    def test_log_axis_does_not_call_custom_tick_generator(self) -> None:
        self.assertNotIn("major, minor = log_decade_ticks(", SOURCE)
        self.assertIn("math.log10(mantissa)", SOURCE)

    def test_channel_tabs_are_not_disabled_during_recording(self) -> None:
        self.assertNotIn("self.tabs.setTabEnabled(1, False)", SOURCE)
        self.assertNotIn("self.tabs.setTabEnabled(2, False)", SOURCE)
        self.assertIn("widget.measurement_section.setEnabled(False)", SOURCE)
        self.assertIn("widget.alarm_section.setEnabled(False)", SOURCE)

    def test_compact_standard_pressure_table(self) -> None:
        header = [
            "Timestamp",
            "Elapsed Time [s]",
            "Record Type",
            "Channel 1 Device",
            "Channel 1 Pressure [mbar]",
            "Channel 2 Device",
            "Channel 2 Pressure [Pa]",
            "PCB Temperature [°C]",
        ]
        rows = [[
            "2026-08-28T00:00:01.250",
            "1.25",
            "MEASUREMENT",
            "BPG400",
            "1.2e-5",
            "PCR260",
            "3.4e-3",
            "42.0",
        ]]
        out_header, out_rows = recording_pressure_table(header, rows)
        self.assertEqual(
            out_header,
            ["Time", "CH1 Device", "CH1 Pressure", "CH1 Unit", "CH2 Device", "CH2 Pressure", "CH2 Unit"],
        )
        self.assertEqual(len(out_rows), 1)
        self.assertEqual(out_rows[0], ["00:00:01.250", "BPG400", "1.200e-5", "mbar", "PCR260", "3.400e-3", "Pa"])


    def test_compact_diagnostic_pressure_table(self) -> None:
        header = [
            "Elapsed Time [s]",
            "Record Type",
            "Channel 1 Mode",
            "Channel 1 Device",
            "Channel 1 Primary Value Name",
            "Channel 1 Primary Value",
            "Channel 1 Primary Unit",
        ]
        rows = [[
            "65.5",
            "MEASUREMENT",
            "vacuum_gauge",
            "BPG400",
            "Pressure",
            "2.5e-6",
            "mbar",
        ]]
        _header, out_rows = recording_pressure_table(header, rows)
        self.assertEqual(
            out_rows,
            [["00:01:05.500", "BPG400", "2.500e-6", "mbar", "", "", ""]],
        )

    def test_compact_table_ignores_event_rows(self) -> None:
        header = [
            "Elapsed Time [s]",
            "Record Type",
            "Channel 1 Device",
            "Channel 1 Pressure [mbar]",
        ]
        rows = [["2.0", "EVENT", "BPG400", "1e-4"]]
        _header, out_rows = recording_pressure_table(header, rows)
        self.assertEqual(out_rows, [])


if __name__ == "__main__":
    unittest.main()
