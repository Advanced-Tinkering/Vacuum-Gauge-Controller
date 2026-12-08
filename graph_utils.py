from __future__ import annotations

import math
from collections.abc import Iterable


def padded_finite_range(
    values: Iterable[float],
    padding_fraction: float = 0.08,
) -> tuple[float, float] | None:
    """Return a padded range for finite values only."""

    finite = [float(value) for value in values if math.isfinite(float(value))]
    if not finite:
        return None

    lower = min(finite)
    upper = max(finite)

    if lower == upper:
        # Give a single value a useful visible range without imposing a
        # quantity-specific absolute scale.
        half_span = max(abs(lower) * 0.08, 1e-12)
        return lower - half_span, upper + half_span

    span = upper - lower
    padding = max(span * float(padding_fraction), 1e-15)
    return lower - padding, upper + padding


def smooth_range(
    current: tuple[float, float] | None,
    target: tuple[float, float] | None,
    delta_seconds: float,
    time_constant_seconds: float = 0.28,
) -> tuple[float, float] | None:
    """Exponentially approach a target view range."""

    if target is None:
        return current

    if current is None:
        return target

    dt = max(0.0, min(float(delta_seconds), 0.25))
    tau = max(1e-6, float(time_constant_seconds))
    alpha = 1.0 - math.exp(-dt / tau)

    lower = current[0] + (target[0] - current[0]) * alpha
    upper = current[1] + (target[1] - current[1]) * alpha

    # Snap once the difference is visually negligible.
    span = max(abs(target[1] - target[0]), 1e-15)
    if (
        abs(lower - target[0]) <= span * 1e-4
        and abs(upper - target[1]) <= span * 1e-4
    ):
        return target

    return lower, upper

GRAPH_TIME_WINDOWS_SECONDS = {
    "30": 30.0,
    "60": 60.0,
    "300": 300.0,
    "600": 600.0,
    "1800": 1800.0,
    "3600": 3600.0,
}


def graph_window_seconds(mode: str) -> float | None:
    """Return the rolling graph window in seconds, or None for retained history."""

    if mode == "rolling_30":  # Compatibility with v69-v73 configs.
        return 30.0
    return GRAPH_TIME_WINDOWS_SECONDS.get(str(mode))




def scale_with_alarm_limits(
    measured_range: tuple[float, float] | None,
    limits: list[tuple[str, float]],
    *,
    max_span_expansion: float = 2.0,
) -> tuple[tuple[float, float] | None, dict[str, str]]:
    """Keep nearby alarms in view; mark distant ones outside the visible range.

    Values are already in graph coordinates (log10 when applicable).
    Unbounded expansion makes a vacuum trace unreadable, so limits farther
    than max_span_expansion measurement spans are indicated at the edge.
    """
    valid = [(name, float(value)) for name, value in limits if math.isfinite(value)]
    if measured_range is None:
        return (padded_finite_range([v for _, v in valid]), {})
    low, high = measured_range
    width = max(high - low, 1e-12)
    near = [v for _, v in valid if low - (max_span_expansion - 1) * width <= v <= high + (max_span_expansion - 1) * width]
    new_range = (min([low] + near), max([high] + near))
    distant = {}
    for name, value in valid:
        if value < new_range[0]:
            distant[name] = "below"
        elif value > new_range[1]:
            distant[name] = "above"
    return new_range, distant
