"""Optional lightweight filtering of reconstructed 0-10 V analog inputs.

Raw voltage remains available independently for diagnostics and recording.
"""
from __future__ import annotations

from collections import deque
import math
import statistics

FILTER_OPTIONS = (0.0, 0.5, 1.0, 2.0, 5.0)


class AnalogVoltageFilter:
    """Three-sample median followed by time-correct exponential smoothing.

    A disabled filter is transparent. The first sample initializes its output.
    Samples must be finite; invalid measurements do not contaminate history.
    """

    def __init__(self) -> None:
        self.samples = deque(maxlen=3)
        self.filtered: float | None = None
        self.last_time: float | None = None

    def reset(self) -> None:
        self.samples.clear()
        self.filtered = None
        self.last_time = None

    def update(self, voltage: float, now: float, tau: float) -> float:
        voltage = float(voltage)
        now = float(now)
        tau = float(tau)
        if not math.isfinite(voltage) or not math.isfinite(now):
            raise ValueError("Non-finite analog sample")
        if tau <= 0:
            self.reset()
            return voltage
        self.samples.append(voltage)
        # Do not delay acquisition startup by filtering two valid first samples.
        median = statistics.median(self.samples) if len(self.samples) == 3 else voltage
        if self.filtered is None or self.last_time is None or now < self.last_time:
            output = median
        else:
            dt = max(0.0, now - self.last_time)
            alpha = -math.expm1(-dt / tau)
            output = self.filtered + alpha * (median - self.filtered)
        self.filtered = output
        self.last_time = now
        return output
