from __future__ import annotations

import json
import math

from core_math import validate_analog_calibration
import os
from pathlib import Path
from typing import Any


CONFIG_VERSION = 4


def _fsync_directory(path: Path) -> None:
    """Best-effort directory fsync after os.replace()."""

    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return

    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    temporary = path.with_name(f".{path.name}.tmp")

    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())

    os.replace(temporary, path)
    _fsync_directory(path.parent)


def atomic_write_json(
    path: Path,
    data: dict[str, Any],
    *,
    backup_path: Path | None = None,
) -> None:
    """
    Atomically replace a JSON file.

    If backup_path is supplied and the current file contains valid JSON, its
    previous contents are written atomically to the backup before replacement.
    """

    if backup_path is not None and path.exists():
        try:
            previous = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(previous, dict):
                validate_config(migrate_config(previous))
        except Exception:
            previous = None

        if isinstance(previous, dict):
            _atomic_write_text(
                backup_path,
                json.dumps(
                    previous,
                    indent=2,
                    ensure_ascii=False,
                    allow_nan=False,
                )
                + "\n",
            )

    _atomic_write_text(
        path,
        json.dumps(
            data,
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        )
        + "\n",
    )


def migrate_config(data: dict[str, Any]) -> dict[str, Any]:
    """Migrate older configuration keys without breaking existing setups."""

    migrated = dict(data)

    channels = migrated.get("channels")
    if isinstance(channels, list):
        migrated_channels = []

        for channel in channels:
            if not isinstance(channel, dict):
                migrated_channels.append(channel)
                continue

            item = dict(channel)

            # Optional per-channel two-point calibration of the reconstructed
            # analog input voltage. Disabled defaults preserve all older setups.
            item.setdefault("analog_calibration_enabled", False)
            item.setdefault("analog_cal_measured_v1", 0.0)
            item.setdefault("analog_cal_reference_v1", 0.0)
            item.setdefault("analog_cal_measured_v2", 10.0)
            item.setdefault("analog_cal_reference_v2", 10.0)

            # v56-v64 internal name. The UI was already generic.
            if item.get("channel_mode") == "pfeiffer_rs485":
                item["channel_mode"] = "rs485_device"

            # Legacy live-graph names used before the fixed time-range choices.
            if item.get("graph_time_mode") == "rolling_30":
                item["graph_time_mode"] = "30"
            elif item.get("graph_time_mode") == "full":
                item["graph_time_mode"] = "3600"

            migrated_channels.append(item)

        migrated["channels"] = migrated_channels

    migrated["config_version"] = CONFIG_VERSION
    return migrated


def validate_config(data: dict[str, Any]) -> None:
    """Reject malformed persisted runtime settings before constructing hardware/UI."""
    global_types = {'input_mode': 'str',
     'divider_ratio': 'number',
     'ads_gain': 'number',
     'sample_interval_ms': 'number',
     'no_gauge_voltage_threshold': 'number',
     'no_gauge_delay_seconds': 'number',
     'display_mode': 'str',
     'ui_theme': 'str',
     'dark_mode': 'bool',
     'tmp112_address': 'number',
     'fan_gpio': 'number',
     'fan_auto': 'bool',
     'fan_on_c': 'number',
     'fan_off_c': 'number',
     'fan_manual_on': 'bool',
     'serial_devices': 'list',
     'ui_scale': 'number',
     'pressure_scale': 'number',
     'buzzer_gpio': 'number',
     'alarm_buzzer_enabled': 'bool',
     'alarm_audio_enabled': 'bool',
     'alarm_audio_volume': 'number',
     'config_version': 'number',
     'recording_mode': 'str',
     'record_include_environment': 'bool',
     'record_include_status': 'bool',
     'record_include_sensor_voltage': 'bool',
     'record_include_gas_calibration': 'bool',
     'record_include_rs485_secondary': 'bool'}
    channel_types = {'channel_mode': 'str',
     'sensor': 'str',
     'unit': 'str',
     'gas': 'str',
     'view_mode': 'str',
     'graph_time_mode': 'str',
     'graph_y_scale': 'str',
     'auto_scale': 'bool',
     'curve_color': 'str',
     'graph_max_points': 'number',
     'show_gas': 'bool',
     'show_calibration': 'bool',
     'show_detection': 'bool',
     'show_measurement_source': 'bool',
     'show_sensor_voltage': 'bool',
     'show_uncorrected_pressure': 'bool',
     'show_rs485_status': 'bool',
     'show_rs485_address': 'bool',
     'show_rs485_secondary': 'bool',
     'show_rs485_controls': 'bool',
     'auto_detect': 'bool',
     'measurement_source': 'str',
     'custom_name': 'str',
     'custom_unit': 'str',
     'custom_mapping_mode': 'str',
     'custom_v1': 'number',
     'custom_y1': 'number',
     'custom_v2': 'number',
     'custom_y2': 'number',
     'custom_table': 'str',
     'custom_formula': 'str',
     'rs485_protocol': 'str',
     'rs485_address_mode': 'str',
     'rs485_manual_address': 'number',
     'rs485_address': 'optional_int',
     'rs485_device_name': 'str',
     'rs485_profile_key': 'str',
     'pump_primary_param': 'number',
     'pump_secondary_params': 'list',
     'pump_show_graph': 'bool',
     'alarm_enabled': 'bool',
     'alarm_on_measurement_error': 'bool',
     'lower_alarm_enabled': 'bool',
     'upper_alarm_enabled': 'bool',
     'lower_alarm_mbar': 'number',
     'upper_alarm_mbar': 'number',
     'custom_alarm_lower': 'number',
     'custom_alarm_upper': 'number',
     'pump_alarm_parameter': 'number',
     'pump_alarm_lower': 'number',
     'pump_alarm_upper': 'number',
     'pump_alarm_on_error': 'bool',
     'alarm_sound_enabled': 'bool',
     'analog_filter_seconds': 'number',
     'analog_calibration_enabled': 'bool',
     'analog_cal_measured_v1': 'number',
     'analog_cal_reference_v1': 'number',
     'analog_cal_measured_v2': 'number',
     'analog_cal_reference_v2': 'number',
     'analog_calibrated_at': 'str',
     'alarm_delay_seconds': 'number',
     'alarm_hysteresis_percent': 'number',
     'adc_channel': 'number',
     'ident_adc_channel': 'number'}
    def check(item, schema):
        for key, kind in schema.items():
            if key not in item:
                continue
            value = item[key]
            if kind == "bool" and not isinstance(value, bool):
                raise ValueError(f"{key} must be boolean")
            if kind == "str" and not isinstance(value, str):
                raise ValueError(f"{key} must be text")
            if kind == "number" and (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)):
                raise ValueError(f"{key} must be a finite number")
            if kind == "optional_int" and value is not None and (isinstance(value, bool) or not isinstance(value, int)):
                raise ValueError(f"{key} must be an integer or null")
            if kind == "list" and not isinstance(value, list):
                raise ValueError(f"{key} must be a list")
    def bounds(item, key, low, high):
        if key in item and not low <= item[key] <= high:
            raise ValueError(f"{key} must be within {low}–{high}")
    def choice(item, key, allowed):
        if key in item and item[key] not in allowed:
            values = ", ".join(str(value) for value in sorted(allowed))
            raise ValueError(f"{key} must be one of: {values}")

    check(data, global_types)
    for key, allowed in (
        ("input_mode", {"hardware", "simulation"}),
        ("display_mode", {"both", "channel_1", "channel_2"}),
        ("ui_theme", {"neutral", "ocean", "forest", "aubergine", "warm"}),
        ("recording_mode", {"standard", "diagnostic"}),
    ):
        choice(data, key, allowed)
    for key, low, high in (("sample_interval_ms", 25, 60000), ("ui_scale", 0.25, 10),
                          ("pressure_scale", 0.25, 10), ("fan_gpio", 0, 27),
                          ("buzzer_gpio", 0, 27), ("alarm_audio_volume", 0, 1),
                          ("no_gauge_voltage_threshold", 0, 10), ("no_gauge_delay_seconds", 0, 3600)):
        bounds(data, key, low, high)
    if data.get("fan_off_c", 40) >= data.get("fan_on_c", 45):
        raise ValueError("Fan OFF temperature must be below Fan ON temperature")
    devices = data.get("serial_devices", [])
    if not all(isinstance(v, str) and v for v in devices):
        raise ValueError("Serial devices must be non-empty paths")
    channels = data.get("channels", [{}, {}])
    if not isinstance(channels, list) or len(channels) > 2:
        raise ValueError("channels must contain at most two channel objects")
    for channel in channels:
        if not isinstance(channel, dict):
            raise ValueError("Each channel must be an object")
        check(channel, channel_types)
        for key, allowed in (
            ("channel_mode", {"vacuum_gauge", "custom_analog", "rs485_device"}),
            ("view_mode", {"graph", "value"}),
            ("graph_time_mode", {"30", "60", "300", "600", "1800", "3600"}),
            ("graph_y_scale", {"linear", "log"}),
            ("curve_color", {"blue", "green", "purple", "orange", "red", "white"}),
            ("analog_filter_seconds", {0, 0.5, 1, 2, 5}),
            ("measurement_source", {"analog", "rs232", "rs485"}),
            ("custom_mapping_mode", {"linear", "table", "formula"}),
            ("rs485_protocol", {"pfeiffer_vacuum", "edwards_serial"}),
            ("rs485_address_mode", {"auto", "manual"}),
        ):
            choice(channel, key, allowed)
        for key, low, high in (("alarm_delay_seconds", 0, 60), ("alarm_hysteresis_percent", 0, 50),
                              ("graph_max_points", 1, 1000000), ("rs485_manual_address", 0, 255)):
            bounds(channel, key, low, high)
        for key in ("adc_channel", "ident_adc_channel", "rs485_manual_address", "pump_primary_param", "pump_alarm_parameter", "graph_max_points"):
            if key in channel and int(channel[key]) != channel[key]:
                raise ValueError(f"{key} must be an integer")
        if channel.get("rs485_address") is not None:
            bounds(channel, "rs485_address", 0, 255)
        secondary = channel.get("pump_secondary_params", [])
        if len(secondary) > 3 or any(v is not None and (isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 999) for v in secondary):
            raise ValueError("Invalid secondary parameter selection")
        if channel.get("analog_calibration_enabled", False):
            validate_analog_calibration(*(channel[k] for k in (
                "analog_cal_measured_v1", "analog_cal_reference_v1", "analog_cal_measured_v2", "analog_cal_reference_v2")))


def load_config_with_backup(
    path: Path,
    backup_path: Path,
) -> tuple[dict[str, Any], str]:
    """
    Load configuration safely.

    Returns (data, source), where source is:
      - "primary"
      - "backup"
      - "default"
    """

    for candidate, source in (
        (path, "primary"),
        (backup_path, "backup"),
    ):
        if not candidate.exists():
            continue

        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except Exception:
            continue

        if isinstance(data, dict):
            try:
                migrated = migrate_config(data)
                validate_config(migrated)
            except (ValueError, TypeError, KeyError, OverflowError):
                continue
            return migrated, source

    return migrate_config({}), "default"
