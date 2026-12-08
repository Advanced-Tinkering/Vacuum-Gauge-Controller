from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "main.py").read_text(encoding="utf-8")


class V76FixTests(unittest.TestCase):
    def test_recording_curve_is_persistent(self) -> None:
        self.assertIn("self.recording_curve = self.recording_graph.plot", SOURCE)
        self.assertIn("self.recording_curve.setClipToView(True)", SOURCE)
        self.assertIn("self.recording_curve.setDownsampling(", SOURCE)
        self.assertIn("self.recording_curve.setData(", SOURCE)
        self.assertNotIn("clipToView=True", SOURCE)

    def test_quick_status_is_reduced(self) -> None:
        block = SOURCE[SOURCE.index("class ChannelStatusDialog"):SOURCE.index("class GaugeController") ]
        self.assertNotIn('("voltage", "SENSOR INPUT"', block)
        self.assertNotIn('("gas", "GAS"', block)
        self.assertNotIn('("calibration", "CALIBRATION"', block)
        self.assertIn('#statusTile QLabel', SOURCE)
        self.assertIn('background: transparent;', SOURCE)

    def test_log_badge_is_centered(self) -> None:
        self.assertIn('Qt.AlignmentFlag.AlignHCenter', SOURCE)

    def test_axis_uses_native_log_ticks(self) -> None:
        self.assertNotIn('major, minor = log_decade_ticks(', SOURCE)
        self.assertIn('math.log10(mantissa)', SOURCE)


if __name__ == "__main__":
    unittest.main()
