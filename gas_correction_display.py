"""Compact, UI-independent label formatting for the gas/correction card."""

from __future__ import annotations

import math


def format_gas_correction(
    *,
    gas: str,
    factor: float,
    defined: bool,
    region: str,
    reference_gas: str = "Air",
    pressure_valid: bool = True,
) -> tuple[str, str]:
    """Return (short correction label, explanatory tooltip).

    The reference gas does not need a gas correction, even when the sensor
    profile does not provide a constant factor for the current pressure.
    No calculated pressure or sensor calibration is modified here.
    """
    if gas == reference_gas:
        return "C = 1", f"{gas} is the reference gas. No additional correction is applied."
    if not pressure_valid:
        return "C = —", "No valid pressure available; the correction factor is not determined."
    if defined and math.isfinite(factor):
        return f"C = {factor:g}", f"Gas correction applied: C = {factor:g}. {region}".strip()
    return (
        "C = N/A",
        "No constant gas-correction factor is defined for this gas and "
        "pressure range. The indicated pressure is shown uncorrected; "
        "its accuracy for this gas may be limited.",
    )
