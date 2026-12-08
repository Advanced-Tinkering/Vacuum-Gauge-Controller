from __future__ import annotations

from typing import Any

REMOTE_PROTOCOL_VERSION = 1


def build_remote_snapshot(
    *,
    channels: list[dict[str, Any]],
    temperature_c: float | None,
    fan_on: bool,
    recording: bool,
    recording_elapsed_s: float,
) -> dict[str, Any]:
    """Build a JSON-safe live snapshot for a future Ethernet client/API."""

    return {
        "protocol_version": REMOTE_PROTOCOL_VERSION,
        "channels": channels,
        "temperature_c": temperature_c,
        "fan_on": bool(fan_on),
        "recording": bool(recording),
        "recording_elapsed_s": max(0.0, float(recording_elapsed_s)),
    }
