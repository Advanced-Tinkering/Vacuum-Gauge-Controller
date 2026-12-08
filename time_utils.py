from __future__ import annotations

def elapsed_time_scale(elapsed_seconds: float) -> tuple[str, float]:
    """Return a human-friendly unit and divisor for elapsed time in seconds."""
    seconds = max(0.0, float(elapsed_seconds))
    if seconds >= 86_400.0:
        return "d", 86_400.0
    if seconds >= 3_600.0:
        return "h", 3_600.0
    if seconds >= 60.0:
        return "min", 60.0
    return "s", 1.0
