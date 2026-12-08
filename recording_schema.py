from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any


DIAGNOSTIC_GLOBAL_FIELDS = (
    "timestamp",
    "elapsed_s",
    "pcb_temperature_C",
    "fan_on",
)

DIAGNOSTIC_CHANNEL_FIELDS = (
    "mode",
    "device",
    "source",
    "status",
    "alarm",
    "adc_channel",
    "adc_voltage_V",
    "input_voltage_V",
    "primary_name",
    "primary_value",
    "primary_unit",
    "identification_resistance_ohm",
    "gas",
    "calibration_factor_C",
    "calibration_region",
    "rs485_address",
    "rs485_device",
    "rs485_error_code",
    "secondary1_name",
    "secondary1_value",
    "secondary1_unit",
    "secondary2_name",
    "secondary2_value",
    "secondary2_unit",
    "secondary3_name",
    "secondary3_value",
    "secondary3_unit",
    "primary_cached",
    "primary_age_s",
)


def diagnostic_header(channel_count: int = 2) -> list[str]:
    header = list(DIAGNOSTIC_GLOBAL_FIELDS)

    for channel in range(1, channel_count + 1):
        header.extend(
            f"ch{channel}_{field}"
            for field in DIAGNOSTIC_CHANNEL_FIELDS
        )

    return header


def _finite_text(value: object, decimals: int) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""

    if not math.isfinite(number):
        return ""

    return f"{number:.{decimals}f}"


def channel_diagnostic_values(
    state: Any,
    parameter_meta: Callable[[Any, int], dict[str, Any]],
) -> list[Any]:
    """Create the unchanged v69 full-diagnostic channel row."""

    if state.channel_mode == "vacuum_gauge":
        device = state.sensor.name
        source = state.measurement_source
        gas = state.gas
        factor = f"{state.factor:.8g}"
        region = state.region
    elif state.channel_mode == "custom_analog":
        device = state.custom_name
        source = "analog"
        gas = ""
        factor = ""
        region = ""
    else:
        device = state.rs485_device_name
        source = "rs485"
        gas = ""
        factor = ""
        region = ""

    secondary: list[Any] = []
    parameters = (
        state.pump_secondary_params
        if state.channel_mode == "rs485_device"
        else [None, None, None]
    )

    for parameter in parameters:
        if parameter is None:
            secondary.extend(["", "", ""])
            continue

        meta = parameter_meta(state, parameter)
        secondary.extend(
            [
                meta.get("name", f"P{parameter:03d}"),
                state.pump_values.get(parameter, "") if (state.rs485_value_fresh(parameter) if hasattr(state, "rs485_value_fresh") else state.status == "OK") else "",
                meta.get("unit", ""),
            ]
        )

    return [
        state.channel_mode,
        device,
        source,
        state.status,
        state.active_alarm_kind or "",
        state.adc_channel,
        _finite_text(state.adc_voltage, 8),
        _finite_text(state.sensor_voltage, 8),
        state.current_name,
        (
            state.current_value
            if state.status == "OK" and isinstance(
                state.current_value,
                (str, int, float),
            ) and not (isinstance(state.current_value, float) and not math.isfinite(state.current_value))
            else ""
        ),
        state.current_unit,
        (
            ""
            if state.ident_resistance_ohm is None
            else f"{state.ident_resistance_ohm:.3f}"
        ),
        gas,
        factor,
        region,
        (
            ""
            if state.rs485_address is None
            else state.rs485_address
        ),
        state.rs485_device_name,
        state.pump_error_code,
        *secondary,
        int(getattr(state, "primary_cached", False)),
        (_finite_text(state.rs485_value_age(state.pump_primary_param), 3)
         if state.channel_mode == "rs485_device" and hasattr(state, "rs485_value_age") else ""),
    ]
