from __future__ import annotations

import math
from typing import Any

from core_math import SafeFormula


def _finite_number(value: object, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be numeric.") from exc

    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite.")

    return number


def _optional_range(
    data: dict[str, Any],
    lower_key: str,
    upper_key: str,
    label: str,
) -> None:
    lower = data.get(lower_key)
    upper = data.get(upper_key)

    lower_value = (
        None
        if lower is None
        else _finite_number(lower, lower_key)
    )
    upper_value = (
        None
        if upper is None
        else _finite_number(upper, upper_key)
    )

    if (
        lower_value is not None
        and upper_value is not None
        and lower_value > upper_value
    ):
        raise ValueError(
            f"{label} minimum is greater than maximum."
        )


def validate_sensor_document(
    document: object,
) -> tuple[str, dict[str, Any]]:
    if not isinstance(document, dict):
        raise ValueError("Sensor file must contain a JSON object.")

    if "name" not in document or "profile" not in document:
        raise ValueError(
            "Sensor file requires 'name' and 'profile'."
        )

    name = str(document["name"]).strip()
    profile = document["profile"]

    if not name:
        raise ValueError("Sensor name is empty.")
    if not isinstance(profile, dict):
        raise ValueError("'profile' must be a JSON object.")

    formula = str(profile.get("formula", "")).strip()
    if not formula:
        raise ValueError("Sensor profile has no formula.")

    # Compile now so an invalid formula is rejected during profile loading,
    # rather than failing only after a measurement starts.
    SafeFormula(formula)

    units = profile.get("units")
    if not isinstance(units, dict) or not units:
        raise ValueError("No pressure units are defined.")

    for unit, unit_data in units.items():
        if not isinstance(unit_data, dict):
            raise ValueError(
                f"Unit '{unit}' must be a JSON object."
            )
        if "to_mbar" not in unit_data:
            raise ValueError(
                f"Unit '{unit}' is missing 'to_mbar'."
            )

        to_mbar = _finite_number(
            unit_data["to_mbar"],
            f"{unit}.to_mbar",
        )
        if to_mbar <= 0:
            raise ValueError(
                f"Invalid to_mbar for {unit}."
            )

    _optional_range(
        profile,
        "valid_voltage_min",
        "valid_voltage_max",
        "Voltage",
    )
    _optional_range(
        profile,
        "pressure_min_mbar",
        "pressure_max_mbar",
        "Pressure",
    )

    identification = profile.get("identification")
    if identification is not None:
        if not isinstance(identification, dict):
            raise ValueError(
                "'identification' must be a JSON object."
            )
        resistance = identification.get("resistance_ohm")
        if resistance is not None:
            if _finite_number(
                resistance,
                "identification.resistance_ohm",
            ) <= 0:
                raise ValueError(
                    "Identification resistance must be positive."
                )

    communication = profile.get("communication")
    if communication is not None and not isinstance(
        communication,
        dict,
    ):
        raise ValueError(
            "'communication' must be a JSON object."
        )

    return name, profile


def validate_rs485_profile_document(
    document: object,
    *,
    fallback_key: str,
) -> tuple[str, dict[str, Any]]:
    if not isinstance(document, dict):
        raise ValueError(
            "RS485 device profile must contain a JSON object."
        )

    key = str(document.get("key", fallback_key)).strip()
    if not key:
        raise ValueError("RS485 profile key is empty.")

    protocol = str(document.get("protocol", "")).strip()
    if not protocol:
        raise ValueError("RS485 profile has no protocol.")

    parameters = document.get("parameters")
    if not isinstance(parameters, dict) or not parameters:
        raise ValueError(
            "RS485 profile has no parameter definitions."
        )

    allowed_types = {0, 1, 2, 4, 7, 10, 11}
    normalized_parameters: set[int] = set()

    for raw_number, meta in parameters.items():
        try:
            number = int(raw_number)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Invalid RS485 parameter number: {raw_number!r}."
            ) from exc

        if not 0 <= number <= 999:
            raise ValueError(
                f"RS485 parameter {number} is outside 000-999."
            )

        if number in normalized_parameters:
            raise ValueError(
                f"Duplicate RS485 parameter {number:03d}."
            )
        normalized_parameters.add(number)

        if not isinstance(meta, dict):
            raise ValueError(
                f"Parameter {number:03d} must be a JSON object."
            )

        if not str(meta.get("name", "")).strip():
            raise ValueError(
                f"Parameter {number:03d} has no name."
            )

        try:
            data_type = int(meta.get("data_type", 1))
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Parameter {number:03d} has invalid data_type."
            ) from exc

        if data_type not in allowed_types:
            raise ValueError(
                f"Parameter {number:03d} uses unsupported "
                f"data_type {data_type}."
            )

    for field in (
        "default_primary",
        "default_alarm_parameter",
    ):
        value = int(document.get(field, 398 if field == "default_primary" else 316))
        if value not in normalized_parameters:
            raise ValueError(
                f"{field} P{value:03d} is not defined in parameters."
            )

    secondary = document.get(
        "default_secondary",
        [316, 310, 326],
    )
    if not isinstance(secondary, list):
        raise ValueError(
            "default_secondary must be a JSON array."
        )

    for value in secondary:
        parameter = int(value)
        if parameter not in normalized_parameters:
            raise ValueError(
                f"default_secondary P{parameter:03d} is not "
                "defined in parameters."
            )

    # v81 profiles can explicitly separate normal dashboard values from
    # Advanced diagnostics/configuration. Legacy imported profiles without
    # these flags keep their previous unrestricted behaviour.
    has_dashboard_scope = any(
        isinstance(meta, dict) and "dashboard" in meta
        for meta in parameters.values()
    )
    if has_dashboard_scope:
        dashboard = {
            int(number)
            for number, meta in parameters.items()
            if bool(meta.get("dashboard", False))
        }
        if not dashboard:
            raise ValueError("Scoped RS485 profile has no dashboard parameters.")
        primary = int(document.get("default_primary", 398))
        if primary not in dashboard:
            raise ValueError("default_primary must be a normal dashboard parameter.")
        for value in secondary:
            if int(value) not in dashboard:
                raise ValueError("default_secondary entries must be normal dashboard parameters.")

    has_alarm_scope = any(
        isinstance(meta, dict) and "alarm" in meta
        for meta in parameters.values()
    )
    if has_alarm_scope:
        alarm_parameters = {
            int(number)
            for number, meta in parameters.items()
            if bool(meta.get("alarm", False)) and bool(meta.get("numeric", False))
        }
        alarm_default = int(document.get("default_alarm_parameter", 316))
        if alarm_default not in alarm_parameters:
            raise ValueError("default_alarm_parameter must be an alarm-enabled numeric parameter.")

    return key, document


def validate_custom_sensor_profile_document(
    document: object,
    *,
    fallback_name: str,
) -> dict[str, Any]:
    if not isinstance(document, dict):
        raise ValueError(
            "Custom sensor profile must contain a JSON object."
        )

    name = str(document.get("name", fallback_name)).strip()
    if not name:
        raise ValueError("Custom sensor profile name is empty.")

    mode = str(
        document.get(
            "mapping_mode",
            document.get("custom_mapping_mode", "linear"),
        )
    ).strip().lower()

    if mode not in {"linear", "table", "formula"}:
        raise ValueError(
            f"Unknown custom sensor mapping mode: {mode}."
        )

    return document
