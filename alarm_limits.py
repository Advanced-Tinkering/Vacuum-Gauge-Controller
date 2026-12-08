"""Pure threshold evaluation used by the per-channel alarm state machine."""
from __future__ import annotations

import math


def limit_alarm_kind(value: float, lower: float, upper: float,
                     lower_enabled: bool, upper_enabled: bool,
                     previous_kind: str | None = None,
                     hysteresis_percent: float = 0.0) -> str | None:
    """Return 'low', 'high' or None. Hysteresis applies only to active alarms."""
    if not all(math.isfinite(float(x)) for x in (value, lower, upper, hysteresis_percent)):
        return None
    h = max(0.0, float(hysteresis_percent)) / 100.0
    if previous_kind == "low":
        lower += abs(lower) * h
    elif previous_kind == "high":
        upper -= abs(upper) * h
    if lower_enabled and value < lower:
        return "low"
    if upper_enabled and value > upper:
        return "high"
    return None
