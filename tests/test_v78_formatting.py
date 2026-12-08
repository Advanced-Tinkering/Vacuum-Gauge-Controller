from __future__ import annotations

import unittest
from pathlib import Path
from recording_helpers import recording_pressure_table

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "main.py").read_text(encoding="utf-8")

class V78FormattingTests(unittest.TestCase):
    def test_axis_uses_compact_scientific_notation(self):
        self.assertIn('return f"{mantissa_label}×10{cls._superscript_exponent(exponent)}"', SOURCE)
        self.assertIn('math.log10(mantissa)', SOURCE)

    def test_table_pivots_channels(self):
        header=["Elapsed Time [s]","Record Type","Channel 1 Device","Channel 1 Pressure [mbar]","Channel 2 Device","Channel 2 Pressure [mbar]"]
        rows=[["79.322","MEASUREMENT","BPG400","1.23456789e-5","PCR260","987.654321"]]
        out_header,out_rows=recording_pressure_table(header,rows)
        self.assertEqual(out_header,["Time","CH1 Device","CH1 Pressure","CH1 Unit","CH2 Device","CH2 Pressure","CH2 Unit"])
        self.assertEqual(out_rows[0],["00:01:19.322","BPG400","1.235e-5","mbar","PCR260","9.877e2","mbar"])

if __name__ == "__main__":
    unittest.main()
