from __future__ import annotations

import math
import unittest
from types import SimpleNamespace

from recording_schema import (
    DIAGNOSTIC_CHANNEL_FIELDS,
    diagnostic_header,
    channel_diagnostic_values,
)


class RecordingSchemaTests(unittest.TestCase):
    def test_header_keeps_v69_shape(self) -> None:
        header = diagnostic_header(2)

        self.assertEqual(
            header[:4],
            [
                "timestamp",
                "elapsed_s",
                "pcb_temperature_C",
                "fan_on",
            ],
        )
        self.assertEqual(
            len(header),
            4 + 2 * len(DIAGNOSTIC_CHANNEL_FIELDS),
        )
        self.assertIn("ch1_adc_voltage_V", header)
        self.assertIn("ch2_secondary3_unit", header)

    def test_nonfinite_voltage_is_blank(self) -> None:
        state = SimpleNamespace(
            channel_mode="custom_analog",
            custom_name="Example",
            measurement_source="analog",
            gas="",
            factor=1.0,
            region="",
            rs485_device_name="",
            pump_secondary_params=[None, None, None],
            pump_values={},
            status="OK",
            active_alarm_kind=None,
            adc_channel=1,
            adc_voltage=float("nan"),
            sensor_voltage=float("inf"),
            current_name="Value",
            current_value=10.0,
            current_unit="unit",
            ident_resistance_ohm=None,
            rs485_address=None,
            pump_error_code="",
        )

        row = channel_diagnostic_values(
            state,
            lambda _state, _parameter: {},
        )

        self.assertEqual(row[6], "")
        self.assertEqual(row[7], "")


if __name__ == "__main__":
    unittest.main()
