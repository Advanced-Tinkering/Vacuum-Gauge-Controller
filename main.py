from __future__ import annotations

from collections import deque
import csv
import copy
import json
import math
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import time
import threading
import wave
from datetime import datetime
from pathlib import Path
from typing import Any

from app_version import APP_TITLE, SOFTWARE_VERSION
from app_logging import LOGGER_NAME, configure_logging
from config_io import (
    CONFIG_VERSION,
    atomic_write_json,
    load_config_with_backup,
)
from core_math import (
    SafeFormula,
    apply_two_point_calibration,
    interpolate_table,
    parse_custom_table,
    validate_analog_calibration,
)
from time_utils import elapsed_time_scale
from analog_filter import AnalogVoltageFilter, FILTER_OPTIONS
from gas_correction_display import format_gas_correction
from degas_monitor import DegasMonitor
from responsive_text import fit_font_pixels
from settings_writer import SettingsWriter
from ui_freeze_monitor import UiFreezeMonitor
from alarm_limits import limit_alarm_kind
from graph_utils import (
    graph_window_seconds,
    padded_finite_range,
    smooth_range,
    scale_with_alarm_limits,
)
from profile_validation import (
    validate_custom_sensor_profile_document,
    validate_rs485_profile_document,
    validate_sensor_document,
)
from recording_schema import (
    channel_diagnostic_values,
    diagnostic_header,
)
from recording_helpers import (
    export_recording,
    find_external_mounts,
    human_size,
    load_semicolon_csv,
    numeric_columns,
    recording_pressure_table,
    sanitize_recording_name,
    unique_path,
)
from remote_protocol import build_remote_snapshot
from runtime_state import (
    AlarmKind,
    AlarmCondition,
    AlarmDelay,
    AlarmRuntime,
    ChannelMode,
    ConnectionStatus,
    MeasurementStatus,
    highest_priority_alarm,
    normalize_channel_mode,
)
from hardware_config import (
    ADS1115_ADDRESSES,
    ADS1115_GAIN,
    BUZZER_GPIO,
    DEFAULT_SERIAL_DEVICES,
    FAN_GPIO,
    IDENT_ADC_CHANNELS,
    IDENT_PULLUP_OHM,
    IDENT_SUPPLY_V,
    MEAS_ADC_CHANNELS,
    RS485_RTS_GPIO,
    TMP112_ADDRESS,
    VOLTAGE_DIVIDER_MULTIPLIER,
    VOLTAGE_DIVIDER_RATIO,
)

import logging

from io_runtime import IOWorker, LatestReader
from edwards_protocol import (
    EdwardsSerial,
    PROTOCOL as EDWARDS_PROTOCOL,
    fault_text as edwards_fault_text,
    parameter_query as edwards_parameter_query,
    supported_pump_identity as edwards_supported_identity,
)
from edwards_ui import EdwardsControlDialog

# Keep pyqtgraph and the application on the same Qt binding.
os.environ["PYQTGRAPH_QT_LIB"] = "PySide6"

# The application has its own stylesheet, so the optional qt6ct platform theme
# is not needed and can otherwise produce verbose palette debug output.
os.environ.pop("QT_QPA_PLATFORMTHEME", None)

import pyqtgraph as pg
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import (
    QApplication,
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QGridLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QSizePolicy,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QScroller,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QStackedWidget,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from touch_widgets import QComboBox
from touch_keyboard import TouchKeyboardDialog, TouchNumberLineEdit

BASE_DIR = Path(__file__).resolve().parent
CHECKMARK_ASSET = (BASE_DIR / "assets" / "checkbox_check.png").as_posix()
CONFIG_PATH = BASE_DIR / "config.json"
CONFIG_BACKUP_PATH = BASE_DIR / "config.backup.json"
LOG_DIR = BASE_DIR / "logs"
USER_SENSOR_DIR = BASE_DIR / "sensors"
RS485_DEVICE_DIR = BASE_DIR / "rs485_devices"
CUSTOM_SENSOR_DIR = BASE_DIR / "custom_sensors"
RECORDINGS_DIR = BASE_DIR / "recordings"

logger = logging.getLogger(LOGGER_NAME)




class ScientificAxisItem(pg.AxisItem):
    """Axis with compact typographic scientific notation."""

    _SUPERSCRIPT_TRANSLATION = str.maketrans(
        {
            "-": "⁻",
            "+": "⁺",
            "0": "⁰",
            "1": "¹",
            "2": "²",
            "3": "³",
            "4": "⁴",
            "5": "⁵",
            "6": "⁶",
            "7": "⁷",
            "8": "⁸",
            "9": "⁹",
        }
    )

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.enableAutoSIPrefix(False)

    @classmethod
    def _superscript_exponent(cls, exponent: int) -> str:
        return str(int(exponent)).translate(cls._SUPERSCRIPT_TRANSLATION)

    @classmethod
    def _scientific_label(cls, value: float) -> str:
        if not math.isfinite(value):
            return ""
        if abs(value) < 1e-300:
            return "0"

        mantissa_text, exponent_text = f"{value:.2e}".split("e")
        mantissa = float(mantissa_text)
        exponent = int(exponent_text)

        if math.isclose(mantissa, round(mantissa), abs_tol=1e-12):
            mantissa_label = str(int(round(mantissa)))
        else:
            mantissa_label = f"{mantissa:.2f}".rstrip("0").rstrip(".")

        return f"{mantissa_label}×10{cls._superscript_exponent(exponent)}"

    def tickValues(self, minVal, maxVal, size):
        if not bool(getattr(self, "logMode", False)):
            return super().tickValues(minVal, maxVal, size)
        # In log mode pyqtgraph passes log10 coordinates, not pressures.
        low, high = sorted((float(minVal), float(maxVal)))
        if not all(map(math.isfinite, (low, high))) or low == high:
            return []
        preferred = []
        for decade in range(max(-300, math.floor(low) - 1), min(300, math.ceil(high) + 2)):
            for mantissa in (1, 1.25, 1.5, 2, 2.5, 3, 4, 5, 6, 8):
                position = decade + math.log10(mantissa)
                if low - 1e-9 <= position <= high + 1e-9:
                    preferred.append(position)
        max_labels = max(2, min(7, int(size / 50)))
        if len(preferred) > max_labels:
            stride = math.ceil(len(preferred) / max_labels)
            preferred = preferred[::stride]
        if len(preferred) < 2:
            preferred = [low + (high - low) * j / 4.0 for j in range(1, 4)]
        return [(1.0, preferred)]

    def tickStrings(self, values, scale, spacing):
        if bool(getattr(self, "logMode", False)):
            output = []
            for coordinate in values:
                exponent = coordinate * scale
                if not math.isfinite(exponent) or not -300 < exponent < 300:
                    output.append("")
                else:
                    output.append(self._scientific_label(10.0 ** exponent))
            return output
        return [self._scientific_label(value * scale) for value in values]


class ElapsedTimeAxisItem(pg.AxisItem):
    """Elapsed-time axis backed by seconds and labeled as s, min, h, or d."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.enableAutoSIPrefix(False)
        self.display_unit = "s"
        self.divisor = 1.0

    def set_elapsed_seconds(self, elapsed_seconds: float) -> bool:
        unit, divisor = elapsed_time_scale(elapsed_seconds)
        changed = unit != self.display_unit or divisor != self.divisor
        self.display_unit = unit
        self.divisor = divisor
        if changed:
            self.update()
        return changed

    def tickStrings(self, values, scale, spacing):
        displayed_spacing = abs(spacing * scale / self.divisor)
        if displayed_spacing >= 1.0:
            decimals = 0
        elif displayed_spacing >= 0.1:
            decimals = 1
        else:
            decimals = 2

        result = []
        for value in values:
            displayed = value * scale / self.divisor
            if abs(displayed) < 1e-12:
                displayed = 0.0
            result.append(f"{displayed:.{decimals}f}")
        return result


class SensorProfile:
    def __init__(self, name: str, data: dict[str, Any]) -> None:
        self.name = name
        self.data = data
        self.formula = SafeFormula(str(data["formula"]))

    @property
    def units(self) -> list[str]:
        return list(self.data["units"].keys())

    @property
    def serial_protocol(self) -> str | None:
        communication = self.data.get("communication", {})
        protocol = communication.get("rs232_protocol")
        return str(protocol) if protocol else None

    @property
    def supports_rs232(self) -> bool:
        return bool(self.data.get("communication", {}).get("rs232", False))

    @property
    def detection_family(self) -> str:
        return str(
            self.data.get(
                "detection_family",
                self.data.get("models", [self.name])[0]
            )
        )

    @property
    def gases(self) -> list[str]:
        gases = set()
        calibration = self.data.get("gas_calibration", {})
        reference = calibration.get("reference_gas")
        if reference:
            gases.add(str(reference))
        for region in calibration.get("regions_mbar", []):
            gases.update(region.get("factors", {}).keys())
        return sorted(gases) or ["Air"]

    def indicated_pressure(self, voltage: float, unit: str) -> float:
        unit_data = self.data["units"][unit]
        variables = {"U": voltage}
        variables.update(
            {
                key: float(value)
                for key, value in unit_data.items()
                if key != "to_mbar"
            }
        )
        variables.update(
            {
                key: float(value)
                for key, value in self.data.get("parameters", {}).items()
            }
        )
        return self.formula.evaluate(variables)

    def to_mbar(self, pressure: float, unit: str) -> float:
        return pressure * float(self.data["units"][unit]["to_mbar"])

    def from_mbar(self, pressure_mbar: float, unit: str) -> float:
        return pressure_mbar / float(self.data["units"][unit]["to_mbar"])

    def pressure_limits_mbar(self) -> tuple[float | None, float | None]:
        lower = self.data.get("pressure_min_mbar")
        upper = self.data.get("pressure_max_mbar")
        return (
            None if lower is None else float(lower),
            None if upper is None else float(upper),
        )

    def voltage_is_in_range(self, voltage: float) -> bool:
        lower = self.data.get("valid_voltage_min")
        upper = self.data.get("valid_voltage_max")
        if lower is not None and voltage < float(lower):
            return False
        if upper is not None and voltage > float(upper):
            return False
        return True

    def pressure_is_in_range(self, pressure: float, unit: str) -> bool:
        pressure_mbar = self.to_mbar(pressure, unit)
        lower, upper = self.pressure_limits_mbar()
        if lower is not None and pressure_mbar < lower:
            return False
        if upper is not None and pressure_mbar > upper:
            return False
        return True

    def calibration(
        self, indicated_pressure: float, unit: str, gas: str
    ) -> tuple[float, str, bool]:
        pressure_mbar = self.to_mbar(indicated_pressure, unit)
        regions = self.data.get("gas_calibration", {}).get("regions_mbar", [])
        if not regions:
            return 1.0, "No gas correction", True

        for region in regions:
            lower = region.get("min")
            upper = region.get("max")
            lower_ok = (
                lower is None
                or pressure_mbar > float(lower)
                or (
                    region.get("min_inclusive", True)
                    and pressure_mbar == float(lower)
                )
            )
            upper_ok = (
                upper is None
                or pressure_mbar < float(upper)
                or (
                    region.get("max_inclusive", True)
                    and pressure_mbar == float(upper)
                )
            )
            if lower_ok and upper_ok:
                factor = region.get("factors", {}).get(gas)
                if factor is None:
                    return 1.0, str(region.get("name", "Calibration range")), False
                return float(factor), str(region.get("name", "Calibration range")), True
        return 1.0, "No matching gas-correction range", False


class SensorDetailsDialog(QDialog):
    """Compact two-level technical overview for every vacuum gauge."""

    def __init__(self, sensor: SensorProfile, parent=None) -> None:
        super().__init__(parent)
        self.sensor = sensor
        self.setWindowTitle(f"Gauge details: {sensor.name}")
        self.resize(760, 650)

        layout = QVBoxLayout(self)
        title = QLabel(
            f"<b>{sensor.data.get('manufacturer', '')} {sensor.name}</b>"
        )
        title.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(title)

        ident = sensor.data.get("identification", {})
        ident_r = ident.get("resistance_ohm")
        ident_text = "Not specified"
        if ident_r is not None:
            ident_text = f"{float(ident_r)/1000:g} kΩ"
            pin = ident.get("pin")
            ref = ident.get("reference_pin")
            if pin or ref:
                ident_text += f"  (Pin {pin} to Pin {ref})"

        communication = sensor.data.get("communication", {})
        communication_modes = []
        if communication.get("analog", False):
            communication_modes.append("Analog")
        if communication.get("rs232", False):
            communication_modes.append("RS232")
        communication_text = ", ".join(communication_modes) or "Not specified"

        formula_display = str(
            sensor.data.get("formula", "n/a")
        ).replace("**", "^")

        # Keep only the essential at-a-glance values above the detail box.
        form = QFormLayout()
        top_rows = [
            (
                "Models:",
                ", ".join(
                    map(
                        str,
                        sensor.data.get("models", [sensor.name]),
                    )
                ),
            ),
            (
                "Measurement range:",
                str(sensor.data.get("measurement_range", "Not specified")),
            ),
            ("Identification resistor:", ident_text),
            ("Formula:", formula_display),
        ]

        for label, value in top_rows:
            value_label = QLabel(value)
            value_label.setWordWrap(True)
            form.addRow(label, value_label)
        layout.addLayout(form)

        # Build consistent Notes information.
        calibration = sensor.data.get("gas_calibration", {})
        regions = calibration.get("regions_mbar", [])
        if regions:
            gases = sorted(
                {
                    str(gas)
                    for region in regions
                    for gas in region.get("factors", {})
                }
            )
            reference = calibration.get("reference_gas")
            gas_text = (
                f"Stored correction factors for {', '.join(gases)}"
                if gases
                else "Calibration regions stored"
            )
            if reference:
                gas_text += f"; reference gas: {reference}"
        else:
            gas_text = "No gas-correction factors stored"

        identification_note = ident.get("note")
        if identification_note:
            identification_text = str(identification_note)
        elif ident_r is not None:
            identification_text = "Identification resistance stored"
        else:
            identification_text = "No identification resistance stored"

        system_ranges = sensor.data.get("measurement_system_ranges", [])
        if system_ranges:
            measurement_text = "; ".join(map(str, system_ranges))
        elif sensor.data.get("filament"):
            measurement_text = f"Filament: {sensor.data['filament']}"
        else:
            measurement_text = "No additional measurement-system note stored"

        # All secondary specifications go into the text field below. Only
        # values actually available in the profile are shown.
        detail_items = []
        secondary_fields = [
            ("Measurement principle", sensor.data.get("measurement_principle")),
            ("Output signal", sensor.data.get("output_signal")),
            ("Communication", communication_text),
            ("Error signal", sensor.data.get("error_signal")),
            ("Accuracy", sensor.data.get("accuracy")),
            ("Repeatability", sensor.data.get("repeatability")),
            ("Response time", sensor.data.get("response_time")),
            (
                "Supply voltage",
                sensor.data.get(
                    "supply_voltage",
                    sensor.data.get("supply"),
                ),
            ),
        ]

        for label, value in secondary_fields:
            if value not in (None, "", [], {}, "Not specified"):
                detail_items.append(f"{label}: {value}")

        note_items = [
            f"• Gas correction: {gas_text}",
            f"• Identification: {identification_text}",
            f"• Measurement system: {measurement_text}",
        ]

        detail_text = "\n\n".join(detail_items)
        if detail_text:
            detail_text += "\n\n"
        detail_text += "Notes:\n\n" + "\n\n".join(note_items)

        details = QTextEdit()
        details.setReadOnly(True)
        details.setPlainText(detail_text)
        details.setMinimumHeight(260)
        layout.addWidget(details, 1)

        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        close.accepted.connect(self.accept)
        close.clicked.connect(self.close)
        layout.addWidget(close)


class DualSimulator:
    """Desktop simulation of the complete V2 ADS1115 input wiring."""

    ID_PULLUP_OHM = IDENT_PULLUP_OHM
    ID_SUPPLY_V = IDENT_SUPPLY_V

    def __init__(self, divider_ratio: float) -> None:
        self.start = time.monotonic()
        self.divider_ratio = divider_ratio
        # Simulate a PSG5xx family on channel 1 and MPG400/401 family on channel 2.
        self.simulated_id_resistors = [27000.0, 85000.0]

    def _measurement_voltage(self, channel: int) -> float:
        t = time.monotonic() - self.start
        if channel == 0:
            normalized = (
                0.72 * math.sin(2 * math.pi * t / 90.0)
                + 0.28 * math.sin(2 * math.pi * t / 37.0)
            )
        else:
            normalized = (
                0.65 * math.sin(2 * math.pi * t / 73.0 + 1.2)
                + 0.35 * math.sin(2 * math.pi * t / 43.0 + 0.4)
            )
        sensor_voltage = 5.05 + 4.95 * normalized
        sensor_voltage += random.gauss(0.0, 0.006)
        return max(0.1, min(10.0, sensor_voltage)) * self.divider_ratio

    def _ident_voltage(self, gauge_index: int) -> float:
        resistance = self.simulated_id_resistors[gauge_index]
        voltage = self.ID_SUPPLY_V * resistance / (
            self.ID_PULLUP_OHM + resistance
        )
        return voltage + random.gauss(0.0, 0.0015)

    def read_adc_voltage(self, channel: int) -> float:
        if channel in (0, 1):
            return self._measurement_voltage(channel)
        if channel == 2:
            return self._ident_voltage(0)
        if channel == 3:
            return self._ident_voltage(1)
        raise ValueError(f"Invalid ADS1115 channel: {channel}")


class _ADS1115Device:
    """Real dual-ADS1115 source for the V2.2 PCB.

    Logical channel 0: U5 (0x48) differential AIN0-AIN1, CH1 measurement
    Logical channel 1: U7 (0x49) differential AIN0-AIN1, CH2 measurement
    Logical channel 2: U5 (0x48) single-ended AIN2, CH1 identification
    Logical channel 3: U7 (0x49) single-ended AIN2, CH2 identification
    """

    def __init__(self, gain: int = 1) -> None:
        self.available = False
        self.last_error = ""
        self.channels = []
        self.ads_devices = []

        try:
            import board
            from adafruit_ads1x15 import ADS1115, AnalogIn, ads1x15

            self.i2c = i2c = board.I2C()
            ads_ch1 = ADS1115(i2c, address=ADS1115_ADDRESSES[0])
            ads_ch2 = ADS1115(i2c, address=ADS1115_ADDRESSES[1])
            ads_ch1.gain = gain
            ads_ch2.gain = gain
            self.ads_devices = [ads_ch1, ads_ch2]

            # Differential measurement rejects voltage offset between the
            # controller GND and each gauge's dedicated signal ground.
            self.channels = [
                AnalogIn(ads_ch1, ads1x15.Pin.A0, ads1x15.Pin.A1),
                AnalogIn(ads_ch2, ads1x15.Pin.A0, ads1x15.Pin.A1),
                AnalogIn(ads_ch1, ads1x15.Pin.A2),
                AnalogIn(ads_ch2, ads1x15.Pin.A2),
            ]
            self.available = True

        except Exception as exc:
            self.last_error = str(exc)
            self.available = False

    def read_adc_voltage(self, channel: int) -> float:
        if not self.available:
            raise RuntimeError(
                "ADS1115 pair unavailable"
                + (f": {self.last_error}" if self.last_error else "")
            )

        if channel < 0 or channel >= len(self.channels):
            raise ValueError(f"Invalid logical ADS1115 channel: {channel}")

        try:
            return float(self.channels[channel].voltage)
        except Exception as exc:
            self.last_error = str(exc)
            raise RuntimeError(
                f"ADS1115 read failed on logical channel {channel}: {exc}"
            ) from exc

    def close(self):
        i2c = getattr(self, "i2c", None)
        if i2c is not None:
            try:
                i2c.deinit()
            except Exception:
                pass


class ADS1115Source:
    """Continuously sample all ADC channels in a hardware-owned thread."""

    def __init__(self, gain=1):
        self.gain = gain
        self.device = None
        self.last_error = ""
        self.reader = LatestReader(self._sample, self._release)

    def _sample(self):
        if self.device is None:
            self.device = _ADS1115Device(self.gain)
        values = tuple(self.device.read_adc_voltage(i) for i in range(4))
        if not all(math.isfinite(v) for v in values):
            raise RuntimeError("ADC returned a non-finite voltage")
        return values

    def _release(self):
        if self.device is not None:
            self.device.close()
            self.device = None

    @property
    def available(self):
        return bool(self.device is not None and self.device.available)

    def read_adc_voltage(self, channel):
        if not 0 <= channel < 4:
            raise ValueError(f"Invalid ADS1115 channel: {channel}")
        try:
            value = self.reader.get()[channel]
            self.last_error = ""
            return value
        except RuntimeError as exc:
            self.last_error = str(exc)
            raise

    def close(self):
        self.reader.close()


class GaugeIdentifier:
    """Calculate and classify the gauge identification resistor."""

    PULLUP_OHM = IDENT_PULLUP_OHM
    SUPPLY_V = IDENT_SUPPLY_V
    DEFAULT_TOLERANCE = 0.12

    def __init__(self, profiles: dict[str, SensorProfile]) -> None:
        self.profiles = profiles

    @staticmethod
    def resistance_from_voltage(voltage: float) -> float | None:
        if voltage <= 0.015:
            return 0.0
        if voltage >= GaugeIdentifier.SUPPLY_V - 0.015:
            return None
        return GaugeIdentifier.PULLUP_OHM * voltage / (
            GaugeIdentifier.SUPPLY_V - voltage
        )

    def detect(
        self, voltage: float, serial_sensor_type: int | None = None
    ) -> dict[str, Any]:
        resistance = self.resistance_from_voltage(voltage)
        if resistance is None:
            return {
                "status": "OPEN",
                "resistance_ohm": None,
                "candidates": [],
                "profile": None,
                "label": "No identification resistor",
            }
        if resistance <= 100.0:
            return {
                "status": "NO_GAUGE",
                "resistance_ohm": resistance,
                "candidates": [],
                "profile": None,
                "label": "No gauge detected",
            }

        candidates: list[tuple[float, SensorProfile]] = []
        for profile in self.profiles.values():
            ident = profile.data.get("identification", {})
            target = ident.get("resistance_ohm")
            if target is None:
                continue
            target = float(target)
            rel_error = abs(resistance - target) / target
            if rel_error <= self.DEFAULT_TOLERANCE:
                candidates.append((rel_error, profile))

        candidates.sort(key=lambda item: item[0])
        profiles = [item[1] for item in candidates]

        # RS232 sensor type gives an unambiguous answer for supported hot-cathode gauges.
        # BPG402-Sx reports sensor type 12 according to INFICON tina46e1-c.
        if serial_sensor_type == 12:
            match = self.profiles.get("BPG402-S")
            if match:
                return self._result("DETECTED", resistance, [match], match)
        # Keep legacy BPG400 sensor type 10 recognizable if an imported profile exists.
        if serial_sensor_type == 10:
            match = self.profiles.get("BPG400")
            if match:
                return self._result("DETECTED", resistance, [match], match)
        if serial_sensor_type == 14:
            match = self.profiles.get("BAG552")
            if match:
                return self._result("DETECTED", resistance, [match], match)

        if not profiles:
            return {
                "status": "UNKNOWN",
                "resistance_ohm": resistance,
                "candidates": [],
                "profile": None,
                "label": f"Unknown ID ({resistance/1000:.2f} kΩ)",
            }

        if len(profiles) == 1:
            return self._result("DETECTED", resistance, profiles, profiles[0])

        # Multiple profiles are safe to auto-select only if their measurement
        # characteristics are equivalent. This is true for PSG5xx variants and
        # MPG400/401, but not for 42 kΩ hot-cathode gauges that need serial disambiguation.
        signatures = {
            (
                p.data.get("formula"),
                p.data.get("pressure_min_mbar"),
                p.data.get("pressure_max_mbar"),
                json.dumps(p.data.get("units", {}), sort_keys=True),
                json.dumps(p.data.get("gas_calibration", {}), sort_keys=True),
            )
            for p in profiles
        }
        if len(signatures) == 1:
            chosen = profiles[0]
            families = sorted({p.detection_family for p in profiles})
            result = self._result(
                "DETECTED_FAMILY", resistance, profiles, chosen
            )
            result["label"] = " / ".join(families)
            return result

        return {
            "status": "AMBIGUOUS",
            "resistance_ohm": resistance,
            "candidates": [p.name for p in profiles],
            "profile": None,
            "label": " / ".join(p.name for p in profiles),
        }

    @staticmethod
    def _result(
        status: str,
        resistance: float,
        candidates: list[SensorProfile],
        chosen: SensorProfile,
    ) -> dict[str, Any]:
        return {
            "status": status,
            "resistance_ohm": resistance,
            "candidates": [p.name for p in candidates],
            "profile": chosen.name,
            "label": chosen.detection_family,
        }


class InficonFrameParser:
    """Parser for INFICON continuous 9-byte hot-cathode RS232 frames."""

    SENSOR_NAMES = {
        10: "BPG400",       # legacy BPG400
        12: "BPG402-S",     # BPG402-Sx, including PN 353-570
        14: "BAG552",
    }

    @staticmethod
    def parse(frame: bytes) -> dict[str, Any] | None:
        if len(frame) != 9:
            return None
        if frame[0] != 7 or frame[1] != 5:
            return None
        if (sum(frame[1:8]) & 0xFF) != frame[8]:
            return None
        sensor_type = frame[7]
        if sensor_type not in InficonFrameParser.SENSOR_NAMES:
            return None

        status = frame[2]
        error = frame[3]
        raw = frame[4] * 256 + frame[5]
        unit_bits = (status >> 4) & 0b11

        if unit_bits == 0:
            pressure_native = 10 ** (raw / 4000.0 - 12.5)
            native_unit = "mbar"
            pressure_mbar = pressure_native
        elif unit_bits == 1:
            pressure_native = 10 ** (raw / 4000.0 - 12.625)
            native_unit = "Torr"
            pressure_mbar = pressure_native * 1.333223684
        elif unit_bits == 2:
            pressure_native = 10 ** (raw / 4000.0 - 10.5)
            native_unit = "Pa"
            pressure_mbar = pressure_native * 0.01
        else:
            return None

        emission_code = status & 0b11
        emission_text = {
            0: "Off",
            1: "25 µA",
            2: "5 mA",
            3: "Degas",
        }[emission_code]

        error_messages: list[str] = []
        warnings: list[str] = []
        if sensor_type == 10:
            # Legacy BPG400 error coding.
            high_nibble = error & 0xF0
            if high_nibble == 0x50:
                warnings.append("Pirani adjustment warning")
            elif high_nibble == 0x80:
                error_messages.append("Bayard-Alpert error")
            elif high_nibble == 0x90:
                error_messages.append("Pirani error")
        elif sensor_type == 12:
            # BPG402-Sx, INFICON tina46e1-c: error byte bits 2, 4, 5 and 7.
            if error & (1 << 2):
                error_messages.append("Pirani error")
            if error & (1 << 4):
                error_messages.append("Hot-cathode error")
            if error & (1 << 5):
                warnings.append("Hot-cathode warning / one filament broken")
            if error & (1 << 7):
                error_messages.append("Electronics / EEPROM error")
        else:
            if error & (1 << 4):
                error_messages.append("Bayard-Alpert sensor error")
            if error & (1 << 6):
                error_messages.append("Hardware / EEPROM failure")

        active_filament = None
        if sensor_type in (12, 14):
            active_filament = 2 if (status & (1 << 6)) else 1

        return {
            "sensor_type": sensor_type,
            "sensor_name": InficonFrameParser.SENSOR_NAMES[sensor_type],
            "pressure_mbar": pressure_mbar,
            "native_unit": native_unit,
            "status_byte": status,
            "error_byte": error,
            "emission": emission_text,
            "degas": emission_code == 3,
            "firmware": frame[6] / 20.0,
            "active_filament": active_filament,
            "errors": error_messages,
            "warnings": warnings,
            "response_value": frame[6],
            "raw_frame": frame.hex(" "),
        }


class SerialGaugePort:
    """Lazy real/simulated serial connection for one vacuum-gauge channel."""

    # BPG402-Sx commands, INFICON tina46e1-c (2019-01).
    BPG402_DEGAS_ON = bytes([3, 16, 196, 1, 213])
    BPG402_DEGAS_OFF = bytes([3, 16, 196, 0, 212])

    # Legacy BPG400 commands retained for imported profiles.
    BPG400_DEGAS_ON = bytes([3, 16, 93, 148, 1])
    BPG400_DEGAS_OFF = bytes([3, 16, 93, 105, 214])

    BAG_COMMANDS = {
        "degas_on": bytes([3, 0x10, 0xC4, 1, 0xD5]),
        "degas_off": bytes([3, 0x10, 0xC4, 0, 0xD4]),
        "emission_on": bytes([3, 0x40, 0x10, 1, 0x51]),
        "emission_off": bytes([3, 0x40, 0x10, 0, 0x50]),
        "filament_auto": bytes([3, 0x10, 0xD3, 0, 0xE3]),
        "filament_manual": bytes([3, 0x10, 0xD3, 1, 0xE4]),
        "filament_1": bytes([3, 0x10, 0xD2, 0, 0xE2]),
        "filament_2": bytes([3, 0x10, 0xD2, 1, 0xE3]),
        "read_filament_status": bytes([3, 0x00, 0xD4, 0, 0xD4]),
        "read_software_version": bytes([3, 0x00, 0xD1, 0, 0xD1]),
    }

    def __init__(
        self,
        channel_index: int,
        device: str,
        simulation: bool = False,
    ) -> None:
        self.channel_index = channel_index
        self.device = device
        self.simulation = simulation
        self.serial = None
        self.buffer = bytearray()
        self.last_frame: dict[str, Any] | None = None
        self.last_frame_time = 0.0
        self.max_frame_age = 1.0
        self.last_error = ""
        self.last_command = ""
        self.last_command_time = 0.0
        self.pending_response_name: str | None = None
        self.pending_response_deadline = 0.0
        self.command_response: dict[str, Any] = {}

    def _ensure_open(self) -> bool:
        if self.simulation:
            return True
        if self.serial is not None and self.serial.is_open:
            return True
        try:
            import serial
            self.serial = serial.Serial(
                self.device,
                baudrate=9600,
                bytesize=8,
                parity=serial.PARITY_NONE,
                stopbits=1,
                timeout=0,
                write_timeout=0.2,
            )
            self.last_error = ""
            return True
        except Exception as exc:
            self.last_error = str(exc)
            self.serial = None
            return False

    @property
    def connected(self) -> bool:
        if self.simulation:
            return True
        return self.serial is not None and bool(self.serial.is_open)

    def close(self) -> None:
        if self.serial is not None:
            try:
                self.serial.close()
            except Exception:
                pass
        self.serial = None
        self.buffer.clear()
        self.last_frame = None
        self.last_frame_time = 0.0
        self.pending_response_name = None

    def poll(self, simulated_sensor_name: str | None = None) -> dict[str, Any] | None:
        now = time.monotonic()
        if self.simulation:
            self.last_frame = self._simulation_frame(simulated_sensor_name)
            self.last_frame_time = now
            return self.last_frame
        if not self._ensure_open():
            self.last_frame = None
            return None
        try:
            available = self.serial.in_waiting
            if available:
                self.buffer.extend(self.serial.read(available))
        except Exception as exc:
            self.close()
            self.last_error = str(exc)
            return None

        # Bound junk input and consume every complete frame, retaining the newest.
        if len(self.buffer) > 65536:
            del self.buffer[:-65536]
        while len(self.buffer) >= 9:
            parsed = InficonFrameParser.parse(bytes(self.buffer[:9]))
            if parsed is None:
                del self.buffer[0]
                continue
            del self.buffer[:9]
            self.last_frame = parsed
            self.last_frame_time = now
            self.last_error = ""
            if self.pending_response_name and now <= self.pending_response_deadline:
                self.command_response[self.pending_response_name] = parsed["response_value"]
                self.pending_response_name = None
        if self.pending_response_name and now > self.pending_response_deadline:
            self.pending_response_name = None
        if self.last_frame is not None and now - self.last_frame_time <= self.max_frame_age:
            return self.last_frame
        self.last_frame = None
        self.last_error = "No current RS232 data"
        return None

    def send(self, gauge_name: str, action: str) -> tuple[bool, str]:
        if gauge_name == "BPG402-S":
            command = {
                "degas_on": self.BPG402_DEGAS_ON,
                "degas_off": self.BPG402_DEGAS_OFF,
            }.get(action)
        elif gauge_name == "BPG400":
            command = {
                "degas_on": self.BPG400_DEGAS_ON,
                "degas_off": self.BPG400_DEGAS_OFF,
            }.get(action)
        elif gauge_name == "BAG552":
            command = self.BAG_COMMANDS.get(action)
        else:
            return False, "The selected gauge has no implemented RS232 control."

        if command is None:
            return False, f"Command '{action}' is not available for {gauge_name}."

        if self.simulation:
            self.last_command = action
            self.last_command_time = time.monotonic()
            if action.startswith("read_"):
                self.command_response[action] = 20
            return True, "Simulated command sent."

        if not self._ensure_open():
            return False, self.last_error or "Serial port is not connected."

        try:
            self.serial.write(command)
            self.last_command = action
            self.last_command_time = time.monotonic()
            if action.startswith("read_"):
                self.pending_response_name = action
                self.pending_response_deadline = time.monotonic() + 1.0
            return True, "Command sent."
        except Exception as exc:
            self.last_error = str(exc)
            return False, str(exc)

    def _simulation_frame(self, sensor_name: str | None) -> dict[str, Any]:
        name = sensor_name if sensor_name in ("BPG402-S", "BPG400", "BAG552") else "BPG402-S"
        t = time.monotonic()
        pressure_mbar = 10 ** (
            -5.5 + 2.0 * math.sin(t / 18.0 + self.channel_index)
        )
        if name == "BPG402-S":
            sensor_type = 12
            active_filament = 1 if int(t / 20) % 2 == 0 else 2
        elif name == "BPG400":
            sensor_type = 10
            active_filament = None
        else:
            sensor_type = 14
            active_filament = 1 if int(t / 20) % 2 == 0 else 2

        degas = self.last_command == "degas_on" and (
            t - self.last_command_time < 180.0
        )
        emission = "Degas" if degas else "5 mA"

        return {
            "sensor_type": sensor_type,
            "sensor_name": name,
            "pressure_mbar": pressure_mbar,
            "native_unit": "mbar",
            "status_byte": 3 if degas else 2,
            "error_byte": 0,
            "emission": emission,
            "degas": degas,
            "firmware": 1.0,
            "active_filament": active_filament,
            "errors": [],
            "response_value": 20,
            "raw_frame": "simulation",
        }



class RS485DeviceProfile:
    """Profile describing readable values and explicitly allowed dashboard controls."""

    def __init__(self, key: str, data: dict[str, Any]) -> None:
        self.key = key
        self.data = data
        self.name = str(data.get("name", key))
        self.match_names = [str(x) for x in data.get("match_names", [])]
        self.parameters: dict[int, dict[str, Any]] = {
            int(number): dict(meta)
            for number, meta in data.get("parameters", {}).items()
        }
        self.has_dashboard_scope = any(
            "dashboard" in meta for meta in self.parameters.values()
        )
        self.has_alarm_scope = any(
            "alarm" in meta for meta in self.parameters.values()
        )
        # Imported legacy profiles without the v81 scope metadata keep their
        # previous behaviour instead of suddenly losing all dashboard values.
        if not self.has_dashboard_scope:
            for meta in self.parameters.values():
                meta.setdefault("dashboard", True)
                if meta.get("control"):
                    meta.setdefault("dashboard_control", True)
        self.default_primary = int(data.get("default_primary", 398))
        self.default_secondary = [
            int(x) for x in data.get("default_secondary", [316, 310, 326])
        ]
        self.default_alarm_parameter = int(
            data.get("default_alarm_parameter", 316)
        )
        self.control_status_parameters = [
            int(x) for x in data.get("control_status_parameters", [])
            if int(x) in self.parameters
        ]

    def parameters_for_scope(self, scope: str) -> list[int]:
        """Return profile parameters suitable for dashboard, alarms or Advanced."""
        if scope == "dashboard":
            return [
                parameter for parameter, meta in sorted(self.parameters.items())
                if (bool(meta.get("dashboard", False)) if self.has_dashboard_scope else True)
            ]
        if scope == "alarm":
            return [
                parameter for parameter, meta in sorted(self.parameters.items())
                if bool(meta.get("numeric", False))
                and (
                    bool(meta.get("alarm", False))
                    if self.has_alarm_scope
                    else (bool(meta.get("dashboard", False)) if self.has_dashboard_scope else True)
                )
            ]
        if scope == "advanced":
            if not self.has_dashboard_scope:
                return []
            return [
                parameter for parameter, meta in sorted(self.parameters.items())
                if not bool(meta.get("dashboard", False))
            ]
        return sorted(self.parameters)

    @staticmethod
    def _normalize_name(value: str) -> str:
        return re.sub(r"[^a-z0-9]", "", str(value).lower())

    def matches(self, device_name: str) -> bool:
        if self.data.get("protocol") == EDWARDS_PROTOCOL:
            # Do not accept arbitrary future devices based only on an nXDS/nXR/nXL
            # prefix. The protocol layer contains the A73501860 allowlist.
            return edwards_supported_identity(device_name)
        normalized = self._normalize_name(device_name)
        return any(
            normalized == self._normalize_name(item)
            for item in self.match_names
        )


class PfeifferVacuumRS485Port:
    """Half-duplex RS485 transport on UART5 using kernel-controlled RTS5/DE.

    Hardware mode requires ``dtoverlay=uart5,rs485``. RTS5 (GPIO15, physical
    pin 10) drives the transceiver DE input and /RE is held low in hardware.
    Direction timing is therefore handled by the UART/kernel rather than by
    Python GPIO scheduling.
    """

    def __init__(
        self,
        device: str,
        de_gpio: int | None = None,
        simulation: bool = False,
    ) -> None:
        self.device = device
        # de_gpio is accepted only for compatibility with older configuration
        # files. It is deliberately not driven by this application.
        self.de_gpio = de_gpio
        self.simulation = simulation
        self.serial = None
        self.last_error = ""
        self.lock = threading.RLock()
        self.timeout = 0.250
        self.sim_controls: dict[int, Any] = {
            1: False, 2: False, 4: True, 10: False, 12: False, 23: True,
            25: 0, 26: 0, 27: 1, 30: 0, 50: False,
            700: 8, 701: 80, 707: 65.0, 708: 100, 717: 66.7,
            719: 20, 720: 50, 721: 3600,
        }

    @staticmethod
    def checksum(payload: str) -> int:
        return sum(payload.encode("ascii")) % 256

    @classmethod
    def request_frame(cls, address: int, parameter: int) -> bytes:
        payload = f"{address:03d}00{parameter:03d}02=?"
        return f"{payload}{cls.checksum(payload):03d}\r".encode("ascii")

    @staticmethod
    def encode_value(value: Any, data_type: int) -> str:
        if data_type == 0:
            return "111111" if bool(value) else "000000"
        if data_type == 1:
            number = int(round(float(value)))
            if not 0 <= number <= 999999:
                raise ValueError("Pfeiffer integer value outside 0–999999")
            return f"{number:06d}"
        if data_type == 2:
            number = int(round(float(value) * 100.0))
            if not 0 <= number <= 999999:
                raise ValueError("Pfeiffer fixed-point value outside encodable range")
            return f"{number:06d}"
        if data_type == 7:
            number = int(round(float(value)))
            if not 0 <= number <= 999:
                raise ValueError("Pfeiffer type-7 value outside 0–999")
            return f"{number:03d}"
        raise ValueError(f"Unsupported writable Pfeiffer data type {data_type}")

    @classmethod
    def control_frame(cls, address: int, parameter: int, value: Any, data_type: int) -> bytes:
        if isinstance(address, bool) or not isinstance(address, int) or not 1 <= address <= 255:
            raise ValueError("Pfeiffer address must be 1–255")
        data = cls.encode_value(value, data_type)
        payload = f"{address:03d}10{parameter:03d}{len(data):02d}{data}"
        return f"{payload}{cls.checksum(payload):03d}\r".encode("ascii")

    @staticmethod
    def decode_value(data: str, data_type: int) -> Any:
        if data_type == 0:
            return data == "111111"
        if data_type in (1, 7):
            return int(data)
        if data_type == 2:
            return int(data) / 100.0
        if data_type in (4, 11):
            return data.strip()
        if data_type == 10:
            # Pfeiffer type 10: mantissa in first four digits and signed/base-10
            # exponent in the final two encoded digits. Keep a conservative
            # decoder; type 10 is not used for the default TC400 pump dashboard.
            try:
                mantissa = int(data[:4]) / 1000.0
                exponent = int(data[4:]) - 20
                return mantissa * (10 ** exponent)
            except Exception:
                return data
        return data

    def _ensure_open(self) -> bool:
        if self.simulation:
            return True
        if self.serial is not None and self.serial.is_open:
            return True
        try:
            import serial
            self.serial = serial.Serial(
                self.device,
                baudrate=9600,
                bytesize=8,
                parity=serial.PARITY_NONE,
                stopbits=1,
                timeout=self.timeout,
                write_timeout=0.2,
            )
            self.last_error = ""
            return True
        except Exception as exc:
            self.serial = None
            self.last_error = str(exc)
            return False

    def close(self) -> None:
        with self.lock:
            if self.serial is not None:
                try:
                    self.serial.close()
                except Exception:
                    pass
            self.serial = None

    def close_gpio(self) -> None:
        # Kept as the public shutdown hook used elsewhere in the application.
        # RS485 direction is now controlled by RTS5 in the kernel, so there is
        # no application-owned GPIO object to close.
        self.close()

    def _simulation_value(self, parameter: int) -> tuple[str, int] | None:
        t = time.monotonic()
        nominal_hz = 820.0
        nominal_rpm = nominal_hz * 60.0
        running = bool(self.sim_controls.get(10, False)) and bool(self.sim_controls.get(23, True))
        if bool(self.sim_controls.get(26, 0)):
            target_percent = float(self.sim_controls.get(707, 65.0))
        elif bool(self.sim_controls.get(2, False)):
            target_percent = float(self.sim_controls.get(717, 66.7))
        else:
            target_percent = 100.0
        actual_hz = nominal_hz * target_percent / 100.0 if running else 0.0
        actual_hz += (4.0 * math.sin(t / 9.0)) if running else 0.0
        actual_rpm = actual_hz * 60.0
        controls: dict[int, tuple[str, int]] = {}
        for p, value in self.sim_controls.items():
            data_type = {1:0,2:0,4:0,10:0,12:0,23:0,25:7,26:7,27:7,30:7,50:0,
                         700:1,701:1,707:2,708:7,717:2,719:1,720:7,721:1}.get(p, 1)
            controls[p] = (self.encode_value(value, data_type), data_type)
        values: dict[int, tuple[str, int]] = {
            **controls,
            300: ("000000", 0),
            302: ("111111" if running and target_percent >= float(self.sim_controls.get(701, 80)) else "000000", 0),
            303: ("Err000", 4),
            304: ("000000", 0),
            305: ("000000", 0),
            306: ("111111" if running else "000000", 0),
            307: ("111111" if running else "000000", 0),
            308: (f"{int(round(nominal_hz * target_percent / 100.0)):06d}", 1),
            309: (f"{max(0, int(round(actual_hz))):06d}", 1),
            310: (f"{int((2.35 + (0.15*math.sin(t/7) if running else 0))*100):06d}", 2),
            311: ("001234", 1),
            312: ("1.23  ", 4),
            313: (f"{int((45.8 + 0.4*math.sin(t/8))*100):06d}", 2),
            314: ("001450", 1),
            315: (f"{int(nominal_hz):06d}", 1),
            316: (f"{int((95 + 12*math.sin(t/6)) if running else 5):06d}", 1),
            319: ("000321", 1),
            324: (f"{int(48 + 3*math.sin(t/10)):06d}", 1),
            326: (f"{int(39 + 2*math.sin(t/12)):06d}", 1),
            330: (f"{int(34 + 2*math.sin(t/15)):06d}", 1),
            342: (f"{int(36 + 2*math.sin(t/13)):06d}", 1),
            346: (f"{int(42 + 3*math.sin(t/11)):06d}", 1),
            349: ("TC600", 4),
            354: ("1.00  ", 4),
            384: (f"{int(38 + 2*math.sin(t/13)):06d}", 1),
            397: (f"{int(round(nominal_rpm * target_percent / 100.0)):06d}", 1),
            398: (f"{max(0, int(round(actual_rpm))):06d}", 1),
            399: (f"{int(nominal_rpm):06d}", 1),
        }
        return values.get(parameter)

    def _exchange(self, address: int, parameter: int) -> str | None:
        if self.simulation:
            simulated = self._simulation_value(parameter)
            if simulated is None or address != 1:
                return None
            data, _ = simulated
            payload = f"{address:03d}10{parameter:03d}{len(data):02d}{data}"
            return f"{payload}{self.checksum(payload):03d}\r"

        try:
            return self.exchange_ascii(self.request_frame(address, parameter)).decode("ascii", errors="strict")
        except Exception as exc:
            self.last_error = str(exc)
            return None

    def exchange_ascii(self, request: bytes, *, allow_identical_reply=False) -> bytes:
        """Read a complete reply, skipping local echo within one bounded deadline.

        Pfeiffer write acknowledgements can be byte-identical to their request.
        That ambiguity is resolved by a separate readback in write_parameter,
        never by treating the identical frame alone as device confirmation.
        """
        with self.lock:
            if not self._ensure_open():
                raise RuntimeError(self.last_error or "Serial port unavailable")
            previous_timeout = self.serial.timeout
            try:
                self.serial.reset_input_buffer()
                self.serial.write(request)
                self.serial.flush()
                deadline = time.monotonic() + self.timeout
                raw = bytearray()
                while time.monotonic() < deadline:
                    self.serial.timeout = max(0.001, deadline - time.monotonic())
                    part = self.serial.read_until(b"\r", 97 - len(raw))
                    raw.extend(part)
                    if len(raw) > 96:
                        raise ValueError("Oversized serial reply")
                    if raw.endswith(b"\r"):
                        frame = bytes(raw)
                        raw.clear()
                        if frame == request and not allow_identical_reply:
                            continue
                        self.last_error = ""
                        return frame
                raise TimeoutError("No complete device reply before serial deadline")
            except Exception:
                self.close()
                raise
            finally:
                if self.serial is not None:
                    self.serial.timeout = previous_timeout

    def query_raw(self, address: int, parameter: int) -> tuple[bool, str]:
        response = self._exchange(address, parameter)
        if not response:
            return False, self.last_error or "No response"
        if not response.endswith("\r"):
            return False, "Response has no CR terminator"
        body = response[:-1]
        if len(body) < 13:
            return False, "Response too short"
        checksum_text = body[-3:]
        if not checksum_text.isdigit():
            return False, "Invalid checksum field"
        payload = body[:-3]
        if self.checksum(payload) != int(checksum_text):
            return False, "Checksum mismatch"
        try:
            response_address = int(payload[0:3])
            action = payload[3:5]
            response_parameter = int(payload[5:8])
            length = int(payload[8:10])
            data = payload[10:10+length]
        except Exception:
            return False, "Malformed response"
        if response_address != address or response_parameter != parameter:
            return False, "Response address/parameter mismatch"
        if action != "10":
            return False, f"Unexpected response action {action}"
        if len(payload) != 10 + length:
            return False, "Response data length mismatch"
        if data in {"NO_DEF", "_RANGE", "_LOGIC"}:
            return False, data
        return True, data

    def read_parameter(
        self, address: int, parameter: int, data_type: int
    ) -> tuple[bool, Any]:
        if self.simulation:
            simulated = self._simulation_value(parameter)
            if simulated is None or address != 1:
                return False, "NO_DEF"
            data, simulated_type = simulated
            return True, self.decode_value(data, simulated_type)
        ok, data = self.query_raw(address, parameter)
        if not ok:
            return False, data
        try:
            return True, self.decode_value(str(data), data_type)
        except Exception as exc:
            return False, str(exc)

    def write_parameter(
        self, address: int, parameter: int, data_type: int, value: Any
    ) -> str:
        """Send one Pfeiffer control telegram. Writes are never retried automatically."""
        request = self.control_frame(address, parameter, value, data_type)
        requested_data = self.encode_value(value, data_type)
        if self.simulation:
            if address != 1:
                raise RuntimeError("No response")
            self.sim_controls[int(parameter)] = self.decode_value(requested_data, data_type)
            return "Device acknowledged command"
        try:
            raw = self.exchange_ascii(request, allow_identical_reply=True)
            response = raw.decode("ascii", errors="strict")
            if not response.endswith("\r"):
                raise ValueError("Response has no CR terminator")
            body = response[:-1]
            if len(body) < 13 or not body[-3:].isdigit():
                raise ValueError("Malformed control acknowledgement")
            payload, checksum_text = body[:-3], body[-3:]
            if self.checksum(payload) != int(checksum_text):
                raise ValueError("Checksum mismatch")
            response_address = int(payload[0:3])
            action = payload[3:5]
            response_parameter = int(payload[5:8])
            length = int(payload[8:10])
            data = payload[10:10 + length]
            if response_address != address or response_parameter != parameter:
                raise ValueError("Response address/parameter mismatch")
            if action != "10" or len(payload) != 10 + length:
                raise ValueError("Unexpected control acknowledgement")
            if data in {"NO_DEF", "_RANGE", "_LOGIC"}:
                raise ValueError(data)
            if data != requested_data:
                raise ValueError("Acknowledged value differs from requested value")
            # An echo alone is never sufficient: verify through a read-only
            # telegram whose response is distinguishable from its request.
            if parameter == 9:
                # Error acknowledgement is an action, not a persistent setpoint.
                # Check the resulting error state instead of requiring P009=1.
                ok, actual = self.query_raw(address, 303)
                if not ok or actual != "Err000":
                    raise ValueError(f"Error reset not confirmed; device error state: {actual}")
                return "Device reports no active error"
            ok, actual = self.query_raw(address, parameter)
            if not ok or actual != requested_data:
                raise ValueError(f"Device readback did not confirm requested value: {actual}")
        except Exception as exc:
            raise RuntimeError(
                f"Command not confirmed; check pump state. {exc}"
            ) from exc
        return "Device acknowledged command"

    def probe(self, address: int) -> tuple[bool, str]:
        ok, name = self.read_parameter(address, 349, 4)
        if ok and str(name).strip():
            return True, str(name).strip()
        return False, str(name)

    def scan(self, preferred: int | None = None, cancel=None) -> tuple[int | None, str]:
        addresses: list[int] = []
        if preferred is not None and 1 <= preferred <= 255:
            addresses.append(preferred)
        addresses.extend(i for i in range(1, 256) if i not in addresses)
        for address in addresses:
            if cancel is not None and cancel.is_set():
                return None, "Scan cancelled"
            ok, name = self.probe(address)
            if ok:
                return address, name
        return None, self.last_error or "No supported RS485 device found"


class PassiveBuzzerOutput:
    """Passive buzzer on BZ_CTRL (GPIO19)."""

    def __init__(self, gpio: int = BUZZER_GPIO, simulation: bool = False) -> None:
        self.gpio = gpio
        self.simulation = simulation
        self.device = None
        self.last_error = ""
        if not simulation:
            try:
                from gpiozero import PWMOutputDevice
                self.device = PWMOutputDevice(
                    gpio, active_high=True, initial_value=0.0, frequency=2731
                )
            except Exception as exc:
                self.last_error = str(exc)

    def set_tone(self, frequency: float, on: bool) -> None:
        if self.simulation:
            return
        if self.device is None:
            return
        try:
            if on:
                self.device.frequency = max(100.0, float(frequency))
                self.device.value = 0.5
            else:
                self.device.value = 0.0
        except Exception as exc:
            self.last_error = str(exc)

    def close(self) -> None:
        if self.device is not None:
            try:
                self.device.value = 0.0
                self.device.close()
            except Exception:
                pass


class AudioToneOutput:
    """Play short alarm tones through the Raspberry Pi system audio output."""

    def __init__(self) -> None:
        self.process = None
        self.last_error = ""
        self.cache_dir = Path("/tmp/gauge_controller_alarm_audio")
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _tone_file(self, frequency: int, duration: float, volume: float) -> Path:
        duration_ms = max(50, int(round(duration * 1000)))
        volume_step = max(0, min(100, int(round(volume * 100))))
        path = self.cache_dir / f"tone_{frequency}_{duration_ms}_{volume_step}.wav"
        if path.exists():
            return path
        rate = 22050
        count = int(rate * duration_ms / 1000.0)
        amplitude = int(32767 * 0.70 * (volume_step / 100.0))
        fade = max(1, int(rate * 0.005))
        frames = bytearray()
        for i in range(count):
            envelope = 1.0
            if i < fade:
                envelope = i / fade
            elif count - i < fade:
                envelope = (count - i) / fade
            sample = int(
                amplitude * envelope * math.sin(2.0 * math.pi * frequency * i / rate)
            )
            frames.extend(struct.pack("<h", sample))
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(rate)
            wav.writeframes(bytes(frames))
        return path

    def play(self, frequency: int, duration: float, volume: float) -> None:
        if shutil.which("aplay") is None:
            self.last_error = "'aplay' not found; install alsa-utils"
            return
        try:
            if self.process is not None and self.process.poll() is None:
                return
            path = self._tone_file(frequency, duration, volume)
            self.process = subprocess.Popen(
                ["aplay", "-q", str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.last_error = ""
        except Exception as exc:
            self.last_error = str(exc)

    def stop(self) -> None:
        if self.process is not None and self.process.poll() is None:
            try:
                self.process.terminate()
            except Exception:
                pass
        self.process = None


class AlarmOutputManager:
    """Generate distinct LOW/HIGH/ERROR patterns on buzzer and Pi audio."""

    PATTERNS = {
        "low": [(0.35, True, 2300), (1.15, False, 0)],
        "high": [
            (0.18, True, 3100),
            (0.15, False, 0),
            (0.18, True, 3100),
            (0.65, False, 0),
        ],
        "error": [
            (0.13, True, 2700),
            (0.12, False, 0),
            (0.13, True, 2700),
            (0.12, False, 0),
            (0.13, True, 2700),
            (0.65, False, 0),
        ],
    }

    def __init__(
        self,
        parent: QWidget,
        buzzer_gpio: int,
        simulation: bool,
        buzzer_enabled: bool,
        audio_enabled: bool,
        audio_volume: float,
    ) -> None:
        self.buzzer = PassiveBuzzerOutput(buzzer_gpio, simulation=simulation)
        self.audio = AudioToneOutput()
        self.buzzer_enabled = buzzer_enabled
        self.audio_enabled = audio_enabled
        self.audio_volume = max(0.0, min(1.0, audio_volume))
        self.active_kind: str | None = None
        self.active_since = time.monotonic()
        self.muted = False
        self.last_on = False
        self.last_frequency = 0
        self.test_kind: str | None = None
        self.test_until = 0.0
        self.test_overrides: tuple[bool, bool, float] | None = None
        self.timer = QTimer(parent)
        self.timer.timeout.connect(self._tick)
        self.timer.start(50)

    def configure(self, buzzer: bool, audio: bool, volume: float) -> None:
        self.buzzer_enabled = bool(buzzer)
        self.audio_enabled = bool(audio)
        self.audio_volume = max(0.0, min(1.0, float(volume)))

    def set_active(self, kind: str | None) -> None:
        if kind not in (None, "low", "high", "error"):
            kind = None
        if kind != self.active_kind:
            self.active_kind = kind
            self.active_since = time.monotonic()
            self.last_on = False
            self.buzzer.set_tone(0, False)
            self.audio.stop()
            if kind is None:
                self.muted = False
            else:
                # A new alarm condition is audible even if a previous condition
                # had been muted.
                self.muted = False

    def mute(self) -> None:
        self.muted = True
        self.buzzer.set_tone(0, False)
        self.audio.stop()

    def test(
        self,
        kind: str,
        duration: float = 3.0,
        buzzer: bool | None = None,
        audio: bool | None = None,
        volume: float | None = None,
    ) -> None:
        self.test_kind = kind
        self.test_until = time.monotonic() + duration
        self.test_overrides = (
            self.buzzer_enabled if buzzer is None else bool(buzzer),
            self.audio_enabled if audio is None else bool(audio),
            self.audio_volume if volume is None else max(0.0, min(1.0, volume)),
        )
        self.active_since = time.monotonic()
        self.last_on = False

    def _effective_kind(self) -> str | None:
        now = time.monotonic()
        if self.test_kind and now < self.test_until:
            return self.test_kind
        if self.test_kind:
            self.test_kind = None
            self.test_overrides = None
            self.last_on = False
        if self.muted:
            return None
        return self.active_kind

    def _tick(self) -> None:
        kind = self._effective_kind()
        if kind is None:
            if self.last_on:
                self.buzzer.set_tone(0, False)
                self.audio.stop()
            self.last_on = False
            return

        pattern = self.PATTERNS[kind]
        total = sum(item[0] for item in pattern)
        elapsed = (time.monotonic() - self.active_since) % total
        selected = pattern[-1]
        cumulative = 0.0
        for segment in pattern:
            cumulative += segment[0]
            if elapsed < cumulative:
                selected = segment
                break
        duration, on, frequency = selected
        buzzer_enabled = self.buzzer_enabled
        audio_enabled = self.audio_enabled
        volume = self.audio_volume
        if self.test_kind and self.test_overrides is not None:
            buzzer_enabled, audio_enabled, volume = self.test_overrides

        if on:
            if buzzer_enabled:
                self.buzzer.set_tone(frequency, True)
            else:
                self.buzzer.set_tone(0, False)
            if not self.last_on and audio_enabled:
                self.audio.play(int(frequency), duration, volume)
        else:
            self.buzzer.set_tone(0, False)
        self.last_on = on
        self.last_frequency = frequency

    def close(self) -> None:
        self.timer.stop()
        self.buzzer.close()
        self.audio.stop()






class _TMP112Device:
    """TMP112 at 0x4B (ADD0 tied to SCL on the V2.2 PCB)."""

    def __init__(self, simulation: bool = False, address: int = TMP112_ADDRESS) -> None:
        self.simulation = simulation
        self.address = address
        self.bus = None
        self.last_error = ""
        if not simulation:
            try:
                from smbus2 import SMBus
                self.bus = SMBus(1)
            except Exception as exc:
                self.last_error = str(exc)

    def read_celsius(self) -> float | None:
        if self.simulation:
            t = time.monotonic()
            return 34.0 + 5.0 * math.sin(t / 35.0)

        if self.bus is None:
            return None
        try:
            raw_word = self.bus.read_word_data(self.address, 0x00)
            # SMBus word order is little-endian; TMP112 sends MSB first.
            raw = ((raw_word & 0xFF) << 8) | ((raw_word >> 8) & 0xFF)
            value = raw >> 4
            if value & 0x800:
                value -= 4096
            return value * 0.0625
        except Exception as exc:
            self.last_error = str(exc)
            return None

    def close(self) -> None:
        if self.bus is not None:
            try:
                self.bus.close()
            except Exception:
                pass


class TMP112Reader:
    def __init__(self, simulation=False, address=TMP112_ADDRESS):
        self.simulation = simulation
        self.address = address
        self.device = None
        self.last_error = ""
        self.reader = LatestReader(self._sample, self._release, interval=0.5)

    def _sample(self):
        if self.device is None:
            self.device = _TMP112Device(self.simulation, self.address)
        value = self.device.read_celsius()
        if value is None:
            raise RuntimeError(self.device.last_error or "Temperature sensor unavailable")
        return value

    def _release(self):
        if self.device is not None:
            self.device.close()
            self.device = None

    def read_celsius(self):
        try:
            value = self.reader.get(max_age=2.0)
            self.last_error = ""
            return value
        except RuntimeError as exc:
            self.last_error = str(exc)
            return None

    def close(self):
        self.reader.close()


class FanOutput:
    """GPIO18 drives AUX_CTRL / fan MOSFET."""

    def __init__(self, simulation: bool = False, gpio: int = FAN_GPIO) -> None:
        self.simulation = simulation
        self.gpio = gpio
        self.device = None
        self.state = False
        self.last_error = ""
        if not simulation:
            try:
                from gpiozero import OutputDevice
                self.device = OutputDevice(gpio, active_high=True, initial_value=False)
            except Exception as exc:
                self.last_error = str(exc)

    def set(self, on: bool) -> None:
        if self.simulation:
            self.state = bool(on)
        elif self.device is not None:
            try:
                self.device.value = 1 if on else 0
                self.state = bool(on)
                self.last_error = ""
            except Exception as exc:
                self.last_error = str(exc)

    def close(self) -> None:
        if self.device is not None:
            try:
                self.device.off()
                self.device.close()
            except Exception:
                pass



class ChannelState:
    def __init__(
        self,
        index: int,
        profiles: dict[str, SensorProfile],
        config: dict[str, Any],
    ) -> None:
        self.index = index
        self.profiles = profiles
        default_sensor = next(iter(profiles))
        sensor_name = config.get("sensor", default_sensor)
        if sensor_name not in profiles:
            for profile in profiles.values():
                if sensor_name in profile.data.get("aliases", []):
                    sensor_name = profile.name
                    break
        if sensor_name not in profiles:
            sensor_name = default_sensor
        self.sensor = profiles[sensor_name]

        self.channel_mode = normalize_channel_mode(
            config.get("channel_mode", ChannelMode.VACUUM_GAUGE),
            index,
        )

        self.unit = config.get("unit", self.sensor.units[0])
        if self.unit not in self.sensor.units:
            self.unit = self.sensor.units[0]
        self.gas = config.get("gas", self.sensor.gases[0])
        if self.gas not in self.sensor.gases:
            self.gas = self.sensor.gases[0]

        # V2.2 logical ADC routing: CH1/CH2 measurement = differential
        # AIN0-AIN1 on U5/U7; CH1/CH2 identification = AIN2 on U5/U7.
        self.adc_channel = MEAS_ADC_CHANNELS[index]
        self.ident_adc_channel = IDENT_ADC_CHANNELS[index]

        self.view_mode = config.get("view_mode", "graph")
        self.graph_time_mode = str(config.get("graph_time_mode", "30"))
        if self.graph_time_mode == "rolling_30":
            self.graph_time_mode = "30"
        if self.graph_time_mode == "full":
            self.graph_time_mode = "3600"
        if self.graph_time_mode not in {"30", "60", "300", "600", "1800", "3600"}:
            self.graph_time_mode = "30"
        self.graph_y_scale = str(config.get("graph_y_scale", "linear")).lower()
        if self.graph_y_scale not in {"linear", "log"}:
            self.graph_y_scale = "linear"
        self.auto_scale = bool(config.get("auto_scale", True))
        self.curve_color = config.get("curve_color", "blue")
        # V2.75: one combined display card. Preserve visibility of either
        # legacy card when loading configurations saved by older versions.
        self.show_gas = bool(config.get("show_gas", True)) or bool(
            config.get("show_calibration", True)
        )
        self.show_calibration = self.show_gas
        self.show_detection = bool(config.get("show_detection", True))
        self.show_measurement_source = bool(config.get("show_measurement_source", True))
        self.show_sensor_voltage = bool(config.get("show_sensor_voltage", True))
        self.show_uncorrected_pressure = bool(config.get("show_uncorrected_pressure", True))
        self.show_rs485_status = bool(config.get("show_rs485_status", True))
        self.show_rs485_address = bool(config.get("show_rs485_address", True))
        self.show_rs485_secondary = bool(config.get("show_rs485_secondary", True))
        self.show_rs485_controls = bool(config.get("show_rs485_controls", True))

        self.auto_detect = bool(config.get("auto_detect", False))
        self.measurement_source = config.get("measurement_source", "analog")
        self.analog_filter_seconds = float(config.get("analog_filter_seconds", 1.0))
        if self.analog_filter_seconds not in FILTER_OPTIONS:
            self.analog_filter_seconds = 1.0
        self.analog_voltage_filter = AnalogVoltageFilter()
        self.filtered_sensor_voltage = float("nan")

        # Optional two-point calibration of the reconstructed external analog
        # voltage. It is channel-specific and disabled by default. Calibration
        # is applied after differential ADC conversion and divider reconstruction,
        # but before gauge/custom-sensor conversion.
        self.analog_calibration_enabled = bool(
            config.get("analog_calibration_enabled", False)
        )
        self.analog_cal_measured_v1 = float(
            config.get("analog_cal_measured_v1", 0.0)
        )
        self.analog_cal_reference_v1 = float(
            config.get("analog_cal_reference_v1", 0.0)
        )
        self.analog_cal_measured_v2 = float(
            config.get("analog_cal_measured_v2", 10.0)
        )
        self.analog_cal_reference_v2 = float(
            config.get("analog_cal_reference_v2", 10.0)
        )
        self.analog_calibrated_at = str(config.get("analog_calibrated_at", ""))

        self.ident_voltage = 0.0
        self.ident_resistance_ohm: float | None = None
        self.detection_status = "MANUAL"
        self.detection_label = "Manual selection"
        self.detection_candidates: list[str] = []
        self.detected_profile_name: str | None = None
        self.serial_info: dict[str, Any] = {}
        self.serial_error = ""
        self.degas_duration_seconds = 180.0
        self.degas_monitor = DegasMonitor()

        # Custom 0-10 V analog sensor.
        self.custom_name = str(config.get("custom_name", "Custom value"))
        self.custom_unit = str(config.get("custom_unit", "unit"))
        self.custom_mapping_mode = str(config.get("custom_mapping_mode", "linear"))
        self.custom_v1 = float(config.get("custom_v1", 0.0))
        self.custom_y1 = float(config.get("custom_y1", 0.0))
        self.custom_v2 = float(config.get("custom_v2", 10.0))
        self.custom_y2 = float(config.get("custom_y2", 100.0))
        self.custom_table = str(config.get("custom_table", "0, 0\n10, 100"))
        self.custom_formula = str(config.get("custom_formula", "V"))

        # Pfeiffer Vacuum RS485 monitoring (channel 2 only).
        self.rs485_protocol = str(config.get("rs485_protocol", "pfeiffer_vacuum"))
        if self.rs485_protocol not in {"pfeiffer_vacuum", EDWARDS_PROTOCOL}:
            self.rs485_protocol = "pfeiffer_vacuum"
        self.rs485_address_mode = str(config.get("rs485_address_mode", "auto"))
        self.rs485_manual_address = int(config.get("rs485_manual_address", 1))
        saved_address = config.get("rs485_address")
        self.rs485_address = int(saved_address) if saved_address is not None else None
        self.rs485_device_name = str(config.get("rs485_device_name", ""))
        self.rs485_profile_key = str(config.get("rs485_profile_key", ""))
        self.rs485_connected = False
        self.rs485_scanning = False
        self.rs485_scan_status = "Not connected"
        self.rs485_needs_refresh = False
        self.rs485_next_scan_time = 0.0
        # Track consecutive failed primary RS485 polls. A single transient serial
        # miss must not tear down an otherwise healthy pump connection.
        self.rs485_consecutive_failures = 0
        self.rs485_last_success_time = 0.0
        self.pump_primary_param = int(config.get("pump_primary_param", 398))
        secondary = config.get("pump_secondary_params", [316, 310, 326])
        self.pump_secondary_params: list[int | None] = [
            None if x in (None, "", "none") else int(x) for x in secondary[:3]
        ]
        while len(self.pump_secondary_params) < 3:
            self.pump_secondary_params.append(None)
        self.pump_show_graph = bool(config.get("pump_show_graph", True))
        self.pump_values: dict[int, Any] = {}
        self.pump_value_times: dict[int, float] = {}
        self.pump_value_failures: set[int] = set()
        self.primary_cached = False
        self.pump_poll_index = 0
        self.pump_error_code = ""
        if self.rs485_protocol == EDWARDS_PROTOCOL:
            self.rs485_profile_key = "Edwards"
            # v81 keeps the normal dashboard intentionally compact. Older v80
            # configurations that selected service/configuration objects are
            # migrated to operational values; those objects remain available
            # through the Advanced Edwards dialog.
            dashboard_parameters = {902, 919, 909, 808, 908, 809, 805}
            if self.pump_primary_param not in dashboard_parameters:
                self.pump_primary_param = 902
            self.pump_secondary_params = [
                parameter if parameter in dashboard_parameters else None
                for parameter in self.pump_secondary_params
            ]
            if not any(parameter is not None for parameter in self.pump_secondary_params):
                self.pump_secondary_params = [919, 909, 808]

        # Alarm settings. Vacuum thresholds stay stored in mbar so unit changes
        # do not change the physical alarm threshold.
        self.alarm_enabled = bool(config.get("alarm_enabled", False))
        self.alarm_on_measurement_error = bool(config.get("alarm_on_measurement_error", True))
        self.alarm_delay_seconds = max(0.0, float(config.get("alarm_delay_seconds", 0.5)))
        self.alarm_hysteresis_percent = max(0.0, min(50.0, float(config.get("alarm_hysteresis_percent", 2.0))))
        self.alarm_delay = AlarmDelay()
        self._last_logged_error = ""
        self._last_error_log_time = 0.0
        self.lower_alarm_enabled = bool(config.get("lower_alarm_enabled", False))
        self.upper_alarm_enabled = bool(config.get("upper_alarm_enabled", False))
        self.lower_alarm_mbar = float(config.get("lower_alarm_mbar", 1e-3))
        self.upper_alarm_mbar = float(config.get("upper_alarm_mbar", 1e2))
        self.custom_alarm_lower = float(config.get("custom_alarm_lower", 0.0))
        self.custom_alarm_upper = float(config.get("custom_alarm_upper", 100.0))
        self.pump_alarm_parameter = int(config.get("pump_alarm_parameter", 908 if self.rs485_protocol == EDWARDS_PROTOCOL else 316))
        self.pump_alarm_lower = float(config.get("pump_alarm_lower", 0.0))
        self.pump_alarm_upper = float(config.get("pump_alarm_upper", 1000.0))
        self.pump_alarm_on_error = bool(config.get("pump_alarm_on_error", True))
        self.alarm_sound_enabled = bool(
            config.get("alarm_sound_enabled", False)
        )
        self.active_alarm_kind: str | None = None
        self.active_alarm_text = ""
        self.alarm_condition_evaluated = False
        self.alarm_runtime = AlarmRuntime()

        # Keep at least one hour at the default 250 ms sample interval.
        # Existing v69-v73 configurations used 7200 points (~30 min).
        self.graph_max_points = max(15000, int(config.get("graph_max_points", 15000)))
        self.times = deque(maxlen=self.graph_max_points)
        self.pressures = deque(maxlen=self.graph_max_points)
        self.graph_start = time.monotonic()
        self.zero_since: float | None = None

        self.last_valid = False
        self.raw_sensor_voltage = float("nan")
        self.filtered_sensor_voltage = float("nan")
        self.sensor_voltage = float("nan")
        self.adc_voltage = float("nan")
        self.indicated = 0.0
        self.factor = 1.0
        self.corrected = 0.0
        self.region = ""
        self.factor_defined = True
        self.current_name = "Pressure"
        self.current_unit = self.unit
        self.current_value: Any = float("nan")
        self.status = MeasurementStatus.INITIALIZING
        self.connection_status = (
            ConnectionStatus.DISCONNECTED
            if self.channel_mode == ChannelMode.RS485_DEVICE
            else ConnectionStatus.NOT_APPLICABLE
        )

    def begin_measurement_cycle(self) -> None:
        """Reset transient alarm output without erasing alarm history."""

        self.active_alarm_kind = None
        self.active_alarm_text = ""
        self.alarm_condition_evaluated = False
        self.status = MeasurementStatus.INITIALIZING
        self.last_valid = False
        self.current_value = float("nan")
        self.corrected = float("nan")
        self.indicated = float("nan")
        self.adc_voltage = float("nan")
        self.raw_sensor_voltage = float("nan")
        self.filtered_sensor_voltage = float("nan")
        self.sensor_voltage = float("nan")
        self.primary_cached = False

    def observe_alarm_transition(self):
        """
        Commit an evaluated alarm condition to the internal state machine.

        Invalid/no-data measurement cycles intentionally do not imply
        ALARM_CLEARED because the physical condition was not evaluated.
        """

        if not self.alarm_condition_evaluated:
            return []

        return self.alarm_runtime.observe(
            self.active_alarm_kind,
            self.active_alarm_text,
        )

    def rs485_value_age(self, parameter: int) -> float:
        timestamp = self.pump_value_times.get(parameter)
        return float("inf") if timestamp is None else max(0.0, time.monotonic() - timestamp)

    def rs485_value_fresh(self, parameter: int) -> bool:
        max_age = max(2.0, float(self.window.config.get("sample_interval_ms", 250)) / 1000 * 8)
        return (parameter in self.pump_values and parameter not in self.pump_value_failures
                and self.rs485_value_age(parameter) <= max_age)

    def calibrated_analog_voltage(self, raw_voltage: float) -> float:
        """Return reconstructed input voltage with optional two-point correction."""

        if not self.analog_calibration_enabled:
            return float(raw_voltage)
        return apply_two_point_calibration(
            raw_voltage,
            self.analog_cal_measured_v1,
            self.analog_cal_reference_v1,
            self.analog_cal_measured_v2,
            self.analog_cal_reference_v2,
        )

    def analog_calibration_gain_offset(self) -> tuple[float, float]:
        """Return y = gain*x + offset for the stored calibration."""

        span = self.analog_cal_measured_v2 - self.analog_cal_measured_v1
        if abs(span) < 1e-12:
            raise ValueError("Analog calibration measured points must differ.")
        gain = (self.analog_cal_reference_v2 - self.analog_cal_reference_v1) / span
        offset = self.analog_cal_reference_v1 - gain * self.analog_cal_measured_v1
        return gain, offset

    def custom_convert(self, voltage: float) -> float:
        mode = self.custom_mapping_mode
        if mode == "linear":
            if self.custom_v2 == self.custom_v1:
                raise ValueError("Custom sensor calibration voltages must differ.")
            return self.custom_y1 + (voltage - self.custom_v1) * (
                self.custom_y2 - self.custom_y1
            ) / (self.custom_v2 - self.custom_v1)
        if mode == "table":
            return interpolate_table(parse_custom_table(self.custom_table), voltage)
        if mode == "formula":
            return SafeFormula(self.custom_formula).evaluate({"V": voltage})
        raise ValueError(f"Unknown custom mapping mode: {mode}")

    def to_config(self) -> dict[str, Any]:
        return {
            "channel_mode": self.channel_mode,
            "sensor": self.sensor.name,
            "unit": self.unit,
            "gas": self.gas,
            "view_mode": self.view_mode,
            "graph_time_mode": self.graph_time_mode,
            "graph_y_scale": self.graph_y_scale,
            "auto_scale": self.auto_scale,
            "curve_color": self.curve_color,
            "graph_max_points": self.graph_max_points,
            "show_gas": self.show_gas,
            "show_calibration": self.show_calibration,
            "show_detection": self.show_detection,
            "show_measurement_source": self.show_measurement_source,
            "show_sensor_voltage": self.show_sensor_voltage,
            "show_uncorrected_pressure": self.show_uncorrected_pressure,
            "show_rs485_status": self.show_rs485_status,
            "show_rs485_address": self.show_rs485_address,
            "show_rs485_secondary": self.show_rs485_secondary,
            "show_rs485_controls": self.show_rs485_controls,
            "auto_detect": self.auto_detect,
            "measurement_source": self.measurement_source,
            "analog_calibration_enabled": self.analog_calibration_enabled,
            "analog_cal_measured_v1": self.analog_cal_measured_v1,
            "analog_cal_reference_v1": self.analog_cal_reference_v1,
            "analog_cal_measured_v2": self.analog_cal_measured_v2,
            "analog_cal_reference_v2": self.analog_cal_reference_v2,
            "analog_calibrated_at": self.analog_calibrated_at,
            "custom_name": self.custom_name,
            "custom_unit": self.custom_unit,
            "custom_mapping_mode": self.custom_mapping_mode,
            "custom_v1": self.custom_v1,
            "custom_y1": self.custom_y1,
            "custom_v2": self.custom_v2,
            "custom_y2": self.custom_y2,
            "custom_table": self.custom_table,
            "custom_formula": self.custom_formula,
            "rs485_protocol": self.rs485_protocol,
            "rs485_address_mode": self.rs485_address_mode,
            "rs485_manual_address": self.rs485_manual_address,
            "rs485_address": self.rs485_address,
            "rs485_device_name": self.rs485_device_name,
            "rs485_profile_key": self.rs485_profile_key,
            "pump_primary_param": self.pump_primary_param,
            "pump_secondary_params": self.pump_secondary_params,
            "pump_show_graph": self.pump_show_graph,
            "alarm_enabled": self.alarm_enabled,
            "alarm_on_measurement_error": self.alarm_on_measurement_error,
            "alarm_delay_seconds": self.alarm_delay_seconds,
            "alarm_hysteresis_percent": self.alarm_hysteresis_percent,
            "lower_alarm_enabled": self.lower_alarm_enabled,
            "upper_alarm_enabled": self.upper_alarm_enabled,
            "lower_alarm_mbar": self.lower_alarm_mbar,
            "upper_alarm_mbar": self.upper_alarm_mbar,
            "custom_alarm_lower": self.custom_alarm_lower,
            "custom_alarm_upper": self.custom_alarm_upper,
            "pump_alarm_parameter": self.pump_alarm_parameter,
            "pump_alarm_lower": self.pump_alarm_lower,
            "pump_alarm_upper": self.pump_alarm_upper,
            "pump_alarm_on_error": self.pump_alarm_on_error,
            "alarm_sound_enabled": self.alarm_sound_enabled,
            "analog_filter_seconds": self.analog_filter_seconds,
        }

    def graph_data_signature(self) -> tuple[Any, ...]:
        """Configuration that changes the meaning/unit of graph samples."""

        if self.channel_mode == "vacuum_gauge":
            return (
                "vacuum_gauge",
                self.sensor.name,
                self.unit,
                self.gas,
                self.measurement_source,
                self.auto_detect,
                self.analog_calibration_enabled,
                self.analog_cal_measured_v1,
                self.analog_cal_reference_v1,
                self.analog_cal_measured_v2,
                self.analog_cal_reference_v2,
            )

        if self.channel_mode == "custom_analog":
            return (
                "custom_analog",
                self.custom_name,
                self.custom_unit,
                self.custom_mapping_mode,
                self.custom_v1,
                self.custom_y1,
                self.custom_v2,
                self.custom_y2,
                self.custom_table,
                self.custom_formula,
                self.analog_calibration_enabled,
                self.analog_cal_measured_v1,
                self.analog_cal_reference_v1,
                self.analog_cal_measured_v2,
                self.analog_cal_reference_v2,
            )

        return (
            "rs485_device",
            self.rs485_address_mode,
            self.rs485_manual_address,
            self.pump_primary_param,
        )

    def graph_elapsed(self) -> float:
        """Elapsed graph time, independent of whether a sample is valid."""

        return max(0.0, time.monotonic() - self.graph_start)

    def reset_graph(self) -> None:
        self.times.clear()
        self.pressures.clear()
        self.graph_start = time.monotonic()


class ResponsivePressureLabel(QLabel):
    """Fit large numbers to the *current* channel width, not just to a QSS mode.

    QSizePolicy.Ignored prevents the 190px single-channel stylesheet from
    enlarging the minimum layout width before the second channel is shown.
    """

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._max_number_pixels = 190
        self._max_message_pixels = 52
        self._applied_pixels = None
        self._fit_scheduled = False
        # The large-value row has an explicit layout stretch. Ignore the
        # QLabel size hint on BOTH axes so an early small font cannot shrink
        # the row and become a permanent upper bound for subsequent fits.
        self.setMinimumSize(0, 0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

    def set_width_mode(self, dual: bool) -> None:
        self._max_number_pixels = 86 if dual else 190
        self._max_message_pixels = 38 if dual else 52
        self.request_fit()

    def setText(self, text: str) -> None:
        changed = text != self.text()
        super().setText(text)
        if changed and hasattr(self, "_fit_scheduled"):
            self.request_fit()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.request_fit()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.request_fit()

    def request_fit(self) -> None:
        if self._fit_scheduled:
            return
        self._fit_scheduled = True
        QTimer.singleShot(0, self._fit_to_width)

    def _fit_to_width(self) -> None:
        self._fit_scheduled = False
        # Hidden pages retain stale geometry. The subsequent showEvent and
        # parent resizeEvent will request a fit using the final live viewport.
        if not self.isVisible() or self.width() <= 0 or self.height() <= 0:
            return
        message = self.property("message") is True
        maximum = self._max_message_pixels if message else self._max_number_pixels
        font = QFont(self.font())
        text = self.text()

        def measure(pixels: int, value: str) -> tuple[int, int]:
            test_font = QFont(font)
            test_font.setPixelSize(pixels)
            metrics = QFontMetrics(test_font)
            return metrics.horizontalAdvance(value), metrics.height()

        pixels = fit_font_pixels(
            text, max(0, self.contentsRect().width() - 16),
            max(0, self.contentsRect().height() - 8),
            maximum, measure, minimum=12,
        )
        if pixels != self._applied_pixels:
            self._applied_pixels = pixels
            # Widget-local font size overrides the fixed QSS sizes without
            # overriding the global colour, warning and theme selectors.
            self.setStyleSheet(f"font-size: {pixels}px;")


class ChannelPanel(QWidget):
    CURVE_COLORS = {
        "blue": "#4da3ff",
        "green": "#4fca8a",
        "purple": "#ad7bea",
        "orange": "#f39a50",
        "red": "#ff626d",
        "white": "#f5f7fa",
    }

    def __init__(self, state: ChannelState) -> None:
        super().__init__()
        self.state = state
        self.setObjectName("channelPanel")
        self.setProperty("channelIndex", state.index + 1)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 14)
        root.setSpacing(8)

        top = QHBoxLayout()
        self.title = QLabel(f"CHANNEL {state.index + 1}")
        self.title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.title.setObjectName("channelTitle")
        self.sensor_label = QLabel()
        self.sensor_label.setMinimumWidth(0)
        self.sensor_label.setObjectName("channelSensor")
        self.degas_badge = QLabel("DEGAS")
        self.degas_badge.setObjectName("degasBadge")
        self.degas_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.degas_badge.hide()
        self.detect_label = QLabel()
        self.detect_label.setObjectName("detectionLabel")
        self.detect_label.setWordWrap(True)
        self.detect_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.title)
        top.addStretch()
        top.addWidget(self.degas_badge)
        top.addWidget(self.sensor_label)
        top_block = QVBoxLayout()
        top_block.setContentsMargins(0, 0, 0, 0)
        top_block.addLayout(top)
        top_block.addWidget(self.detect_label)
        root.addLayout(top_block)

        self.alarm_container = QWidget()
        self.alarm_container.setObjectName("alarmContainer")
        alarm_layout = QHBoxLayout(self.alarm_container)
        alarm_layout.setContentsMargins(6, 5, 6, 5)
        alarm_layout.setSpacing(6)
        self.alarm_banner = QLabel()
        self.alarm_banner.setObjectName("channelAlarm")
        self.alarm_banner.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.alarm_banner.setWordWrap(True)
        self.ack_alarm_button = QPushButton("Acknowledge")
        self.ack_alarm_button.setObjectName("alarmActionButton")
        self.ack_alarm_button.clicked.connect(lambda: self.state.window.acknowledge_alarm(self.state.index))
        self.dismiss_alarm_button = QPushButton("Dismiss")
        self.dismiss_alarm_button.setObjectName("alarmActionButton")
        self.dismiss_alarm_button.clicked.connect(lambda: self.state.window.dismiss_alarm(self.state.index))
        alarm_layout.addWidget(self.alarm_banner, 1)
        alarm_layout.addWidget(self.ack_alarm_button)
        alarm_layout.addWidget(self.dismiss_alarm_button)
        self.alarm_container.hide()
        root.addWidget(self.alarm_container)

        self.info_row = QWidget()
        info_layout = QHBoxLayout(self.info_row)
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setSpacing(8)
        self.info_cards: list[QWidget] = []
        self.info_captions: list[QLabel] = []
        self.info_values: list[QLabel] = []
        self.info_card_parameters: list[int | None] = [None, None, None]
        for card_index in range(3):
            card = QWidget()
            card.setObjectName("smallCard")
            card.setProperty("editable", False)
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(8, 4, 8, 4)
            card_layout.setSpacing(2)
            caption = QLabel()
            caption.setObjectName("smallCaption")
            value = QLabel()
            value.setObjectName("smallValue")
            value.setWordWrap(True)
            card_layout.addWidget(caption)
            if card_index == 0:
                # A single, two-line card: caption above, gas and factor on
                # one horizontal line. This leaves the graph's height intact.
                gas_line = QHBoxLayout()
                gas_line.setContentsMargins(0, 0, 0, 0)
                gas_line.setSpacing(10)
                gas_line.addWidget(value)
                self.gas_correction_separator = QLabel("|")
                self.gas_correction_separator.setObjectName("smallCaption")
                gas_line.addWidget(self.gas_correction_separator)
                self.gas_correction_inline = QLabel("C = —")
                self.gas_correction_inline.setObjectName("smallValue")
                self.gas_correction_inline.setWordWrap(False)
                gas_line.addWidget(self.gas_correction_inline)
                gas_line.addStretch(1)
                card_layout.addLayout(gas_line)
            else:
                card_layout.addWidget(value)
            card.setMinimumWidth(0)
            card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            info_layout.addWidget(card, 1)
            card.mousePressEvent = (
                lambda event, idx=card_index: self._edit_pump_card(idx)
            )
            self.info_cards.append(card)
            self.info_captions.append(caption)
            self.info_values.append(value)
        self.gas_card = self.info_cards[0]
        self.calibration_card = self.info_cards[1]
        self.gas_value = self.info_values[0]
        self.calibration_value = self.gas_correction_inline
        root.addWidget(self.info_row)

        self.pump_action_row = QWidget()
        self.pump_action_row.setObjectName("pumpActionRow")
        pump_actions = QHBoxLayout(self.pump_action_row)
        pump_actions.setContentsMargins(0, 0, 0, 0)
        pump_actions.setSpacing(8)
        self.pump_start_stop_button = QPushButton("START PUMP")
        self.pump_start_stop_button.setObjectName("pumpActionButton")
        self.pump_start_stop_button.clicked.connect(
            lambda: self.state.window.toggle_rs485_pump(self.state.index)
        )
        self.pump_mode_button = QPushButton("STANDBY")
        self.pump_mode_button.setObjectName("pumpActionButton")
        self.pump_mode_button.clicked.connect(
            lambda: self.state.window.toggle_rs485_standby(self.state.index)
        )
        self.pump_ack_button = QPushButton("ACK ERROR")
        self.pump_ack_button.setObjectName("pumpActionButton")
        self.pump_ack_button.clicked.connect(
            lambda: self.state.window.acknowledge_rs485_error(self.state.index)
        )
        pump_actions.addWidget(self.pump_start_stop_button, 1)
        pump_actions.addWidget(self.pump_mode_button, 1)
        pump_actions.addWidget(self.pump_ack_button, 1)
        self.pump_action_row.hide()
        root.addWidget(self.pump_action_row)

        self.stack = QStackedWidget()
        graph_page = QWidget()
        graph_layout = QVBoxLayout(graph_page)
        graph_layout.setContentsMargins(0, 0, 0, 0)
        self.pressure_label = QLabel("0.000e+00")
        self.pressure_label.setObjectName("channelPressure")
        self.pressure_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pressure_label.setWordWrap(False)
        self.pressure_label.setProperty("dualView", state.window.display_mode == "both")
        self.pressure_label.setProperty("editable", False)
        self.pressure_label.mousePressEvent = lambda event: self._edit_primary_pump_value()
        self.details_label = QLabel()
        self.details_label.setObjectName("channelDetails")
        self.details_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.details_label.setWordWrap(True)

        self.elapsed_axis = ElapsedTimeAxisItem(orientation="bottom")
        self.graph = pg.PlotWidget(
            axisItems={
                "left": ScientificAxisItem(orientation="left"),
                "bottom": self.elapsed_axis,
            }
        )
        self.graph.setMinimumWidth(0)
        self.graph.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.graph.hideButtons()
        self.graph.setBackground(None)
        self.graph.setStyleSheet(
            "background: transparent; border: none;"
        )
        self.graph.viewport().setAutoFillBackground(False)
        self.graph.viewport().setStyleSheet(
            "background: transparent; border: none;"
        )
        self.graph.showGrid(x=True, y=True, alpha=0.18)
        self.graph_label_color = "#9ca5ae"

        # Measurement data and graph rendering are intentionally decoupled.
        # New samples arrive at the measurement rate, while the viewport is
        # animated independently at ~30 FPS.
        self._target_y_range: tuple[float, float] | None = None
        self._current_y_range: tuple[float, float] | None = None
        self._last_render_time = time.monotonic()
        self._warning_type: str | None = None
        self._message_mode: bool | None = None
        self._alarm_visual_signature: tuple[str, bool] | None = None
        graph_tick_font = QFont("Arial", int(round(9 * getattr(state.window, "ui_scale", 2.0))))
        self.graph.getAxis("left").setTickFont(graph_tick_font)
        self.graph.getAxis("bottom").setTickFont(graph_tick_font)
        self.graph.setLabel("bottom", "Elapsed time", units="s", color=self.graph_label_color, **{"font-size": "9pt"})
        self.curve = self.graph.plot(
            [],
            [],
            pen=pg.mkPen(width=3),
            connect="finite",
        )
        self.curve.setClipToView(True)
        self.curve.setDownsampling(auto=True, method="peak")
        self.lower_line = pg.InfiniteLine(angle=0, movable=False, pen=pg.mkPen("#ffb020", width=2, style=Qt.PenStyle.DashLine))
        self.upper_line = pg.InfiniteLine(angle=0, movable=False, pen=pg.mkPen("#ff4f5e", width=2, style=Qt.PenStyle.DashLine))
        self._alarm_line_actual: dict[str, float] = {}
        self._alarm_display_signature = None
        self.graph.addItem(self.lower_line)
        self.graph.addItem(self.upper_line)
        self.pressure_label.setMinimumHeight(int(round(42 * getattr(state.window, "pressure_scale", 3.0))))
        graph_layout.addWidget(self.pressure_label)
        graph_layout.addWidget(self.details_label)
        self.graph_scale_badge = QLabel("LOG SCALE")
        self.graph_scale_badge.setObjectName("graphScaleBadge")
        self.graph_scale_badge.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )
        self.graph_scale_badge.hide()
        graph_layout.addWidget(
            self.graph_scale_badge,
            0,
            Qt.AlignmentFlag.AlignHCenter,
        )
        self.alarm_graph_hint = QLabel("")
        self.alarm_graph_hint.setWordWrap(True)
        self.alarm_graph_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.alarm_graph_hint.hide()
        graph_layout.addWidget(self.alarm_graph_hint)
        graph_layout.addWidget(self.graph, 1)

        value_page = QWidget()
        value_layout = QVBoxLayout(value_page)
        value_layout.addStretch(1)
        self.big_pressure = ResponsivePressureLabel("0.000e+00")
        self.big_pressure.setObjectName("bigChannelPressure")
        self.big_pressure.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.big_pressure.setWordWrap(False)
        self.big_pressure.setProperty("dualView", state.window.display_mode == "both")
        self.big_pressure.setProperty("editable", False)
        self.big_pressure.mousePressEvent = lambda event: self._edit_primary_pump_value()
        self.big_unit = QLabel(state.unit)
        self.big_unit.setObjectName("bigChannelUnit")
        self.big_unit.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.big_inline_unit = QLabel("")
        self.big_inline_unit.setObjectName("bigChannelUnit")
        self.big_inline_unit.setAlignment(
            Qt.AlignmentFlag.AlignLeft
            | Qt.AlignmentFlag.AlignVCenter
        )
        self.big_inline_unit.hide()

        value_row = QHBoxLayout()
        value_row.setContentsMargins(0, 0, 0, 0)
        value_row.setSpacing(12)
        # Give the pressure label the available row width; do not let a large
        # one-channel font impose a stale minimum width in dual-channel mode.
        value_row.addWidget(self.big_pressure, 1)
        value_row.addWidget(self.big_inline_unit)

        self.big_detail = QLabel()
        self.big_detail.setObjectName("bigChannelDetail")
        self.big_detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.big_detail.setWordWrap(True)
        # Give the numeric row real vertical space instead of sizing it from
        # its current font. Without stretch, an early fit to a short row makes
        # the row shorter again, locking the number at a tiny font size.
        value_layout.addLayout(value_row, 4)
        value_layout.addWidget(self.big_unit)
        value_layout.addWidget(self.big_detail)
        value_layout.addStretch(1)
        self.stack.addWidget(graph_page)
        self.stack.addWidget(value_page)
        self.stack.currentChanged.connect(self._on_display_page_changed)
        root.addWidget(self.stack, 1)
        self.refresh_configuration()

    def _on_display_page_changed(self, _index: int) -> None:
        """Refit after Qt switches the stacked page and relays its geometry."""
        self.big_pressure.request_fit()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "big_pressure"):
            self.big_pressure.request_fit()

    def update_degas_badge(self) -> None:
        if (self.state.channel_mode != ChannelMode.VACUUM_GAUGE
                or self.state.measurement_source != "rs232"):
            self.degas_badge.hide()
            return
        label, kind = self.state.degas_monitor.display(time.monotonic())
        self.degas_badge.setText(label)
        self.degas_badge.setToolTip(self.state.degas_monitor.status_text(time.monotonic()))
        if self.degas_badge.property("degasKind") != kind:
            self.degas_badge.setProperty("degasKind", kind)
            self.degas_badge.style().unpolish(self.degas_badge)
            self.degas_badge.style().polish(self.degas_badge)
        self.degas_badge.setVisible(bool(label))

    def _set_card(self, index: int, caption: str, value: str, visible: bool = True) -> None:
        self.info_captions[index].setText(caption)
        self.info_values[index].setText(value)
        self.info_cards[index].setVisible(visible)


    def _edit_pump_card(self, index: int) -> None:
        if self.state.channel_mode != ChannelMode.RS485_DEVICE:
            return
        parameter = self.info_card_parameters[index]
        if parameter is None:
            return
        meta = self.state.window.rs485_parameter_meta(self.state, parameter)
        if meta.get("control"):
            self.state.window.edit_rs485_parameter(self.state.index, parameter)

    def _edit_primary_pump_value(self) -> None:
        if self.state.channel_mode != ChannelMode.RS485_DEVICE:
            return
        meta = self.state.window.rs485_parameter_meta(
            self.state, self.state.pump_primary_param
        )
        if meta.get("control"):
            self.state.window.edit_rs485_parameter(
                self.state.index, self.state.pump_primary_param
            )

    @staticmethod
    def _set_editable(widget: QWidget, editable: bool) -> None:
        editable = bool(editable)
        if widget.property("editable") == editable:
            return
        widget.setProperty("editable", editable)
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    def _refresh_pump_controls(self) -> None:
        s = self.state
        visible = (
            s.channel_mode == ChannelMode.RS485_DEVICE
            and s.show_rs485_controls
        )
        self.pump_action_row.setVisible(visible)
        if not visible:
            return
        connected = bool(s.rs485_connected and s.rs485_address is not None)
        self.pump_start_stop_button.setEnabled(connected)
        self.pump_mode_button.setEnabled(connected)
        if s.rs485_protocol == EDWARDS_PROTOCOL:
            status1 = int(s.pump_values.get(829, 0) or 0)
            frequency = float(s.pump_values.get(802, 0) or 0)
            running = bool(status1 & (1 << 1)) or frequency > 0
            standby = bool(status1 & (1 << 2))
            self.pump_start_stop_button.setText("STOP PUMP" if running else "START PUMP")
            self.pump_mode_button.setText("FULL SPEED" if standby else "STANDBY")
            self.pump_ack_button.hide()
        else:
            pumping_station = s.pump_values.get(10)
            running = bool(pumping_station) if pumping_station is not None else False
            standby = bool(s.pump_values.get(2, False))
            self.pump_start_stop_button.setText("STOP PUMP" if running else "START PUMP")
            self.pump_mode_button.setText("FULL SPEED" if standby else "STANDBY")
            error_active = s.window._pump_error_active(str(s.pump_values.get(303, "")))
            self.pump_ack_button.setVisible(error_active)
            self.pump_ack_button.setEnabled(connected and error_active)

    def refresh_configuration(self) -> None:
        s = self.state
        self.update_degas_badge()
        self.sensor_label.hide()
        if s.channel_mode == ChannelMode.RS485_DEVICE:
            device_title = s.rs485_device_name or "RS485"
            self.title.setText(f"CHANNEL {s.index + 1} · {device_title}")
        else:
            self.title.setText(f"CHANNEL {s.index + 1}")
        dual_view = s.window.display_mode == "both"
        for widget in (self.big_pressure, self.pressure_label):
            widget.setProperty("dualView", dual_view)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        self.big_pressure.set_width_mode(dual_view)

        use_log = (
            s.channel_mode == ChannelMode.VACUUM_GAUGE
            and s.graph_y_scale == "log"
        )
        self.graph.getPlotItem().setLogMode(x=False, y=use_log)
        self.graph_scale_badge.setVisible(use_log)
        self.graph.showGrid(
            x=True,
            y=True,
            alpha=0.28 if use_log else 0.18,
        )
        self._current_y_range = None
        self._target_y_range = None

        detection_lines = []
        if s.channel_mode == ChannelMode.VACUUM_GAUGE:
            if s.show_detection:
                status = (
                    f"Auto detected · {s.sensor.name}"
                    if s.auto_detect
                    else f"Manually selected · {s.sensor.name}"
                )
                detection_lines.append(f"Gauge: {status}")
            if s.show_measurement_source:
                source = "RS232" if s.measurement_source == "rs232" else "Analog"
                detection_lines.append(f"Measurement source: {source}")
            self._set_card(0, "MEASURED GAS  /  CORRECTION", s.gas, s.show_gas)
            self.gas_value.setWordWrap(False)
            self.gas_correction_separator.show()
            self.calibration_value.show()
            # Never show an old gas factor while switching configurations.
            self._set_gas_correction_display(pressure_valid=False)
            self.info_cards[1].hide()
            self.info_cards[2].hide()
            self.info_row.setVisible(s.show_gas)
            self.stack.setCurrentIndex(0 if s.view_mode == "graph" else 1)
            axis_title = (
                f"Pressure ({s.unit}) · logarithmic"
                if use_log
                else f"Pressure ({s.unit})"
            )
        elif s.channel_mode == ChannelMode.CUSTOM_ANALOG:
            if s.show_detection:
                detection_lines.append(f"Custom analog sensor · {s.custom_name}")
            if s.show_measurement_source:
                detection_lines.append("Input: 0–10 V analog")
            for card in self.info_cards:
                card.hide()
            self.info_row.hide()
            self.stack.setCurrentIndex(0 if s.view_mode == "graph" else 1)
            axis_title = f"{s.custom_name} ({s.custom_unit})"
        else:
            if s.show_rs485_status:
                device = s.rs485_device_name or "RS485 device"
                detection_lines.append(f"RS485 · {device} · {s.rs485_scan_status}")
            if s.show_rs485_address:
                address = f"{s.rs485_address:03d}" if s.rs485_address is not None else "searching"
                detection_lines.append(f"Address: {address}")
            self.stack.setCurrentIndex(0 if s.pump_show_graph else 1)
            axis_title = s.window.rs485_axis_title(s, s.pump_primary_param)
            primary_meta = s.window.rs485_parameter_meta(s, s.pump_primary_param)
            primary_editable = bool(
                primary_meta.get("control")
                and primary_meta.get("dashboard_control", False)
            )
            self._set_editable(self.pressure_label, primary_editable)
            self._set_editable(self.big_pressure, primary_editable)
            self._refresh_pump_cards()
            self._refresh_pump_controls()

        if s.channel_mode != ChannelMode.RS485_DEVICE:
            self._set_editable(self.pressure_label, False)
            self._set_editable(self.big_pressure, False)
            self.pump_action_row.hide()
        self.detect_label.setText("\n".join(detection_lines))
        self.detect_label.setVisible(bool(detection_lines))
        self.graph.setLabel(
            "left",
            axis_title,
            color=self.graph_label_color,
            **{"font-size": "9pt"},
        )
        self.curve.setPen(
            pg.mkPen(
                self.CURVE_COLORS.get(s.curve_color, "#4da3ff"),
                width=3,
            )
        )
        self.update_alarm_lines()

    def _refresh_pump_cards(self) -> None:
        s = self.state
        self.gas_correction_separator.hide()
        self.calibration_value.hide()
        self.gas_value.setWordWrap(True)
        if not s.show_rs485_secondary:
            for i, card in enumerate(self.info_cards):
                self.info_card_parameters[i] = None
                self._set_editable(card, False)
                card.hide()
            self.info_row.hide()
            return
        any_visible = False
        for i, parameter in enumerate(s.pump_secondary_params):
            self.info_card_parameters[i] = parameter
            if parameter is None:
                self._set_editable(self.info_cards[i], False)
                self.info_cards[i].hide()
                continue
            meta = s.window.rs485_parameter_meta(s, parameter)
            value = s.pump_values.get(parameter)
            editable = bool(
                meta.get("control")
                and meta.get("dashboard_control", False)
            )
            caption = str(meta.get("name", f"P{parameter:03d}")).upper()
            if editable:
                caption += " · SET"
            self._set_card(
                i,
                caption,
                s.window.format_rs485_value(value, meta) + (
                    f" · CACHED ({s.rs485_value_age(parameter):.1f} s)"
                    if value is not None and not s.rs485_value_fresh(parameter) else ""
                ),
                True,
            )
            self._set_editable(self.info_cards[i], editable)
            self.info_cards[i].setToolTip(
                "Tap to change this device setting" if editable else ""
            )
            any_visible = True
        self.info_row.setVisible(any_visible)



    def update_alarm_lines(self) -> None:
        s = self.state
        lower_visible = False
        upper_visible = False
        lower = upper = 0.0

        if s.alarm_enabled:
            if s.channel_mode == ChannelMode.VACUUM_GAUGE:
                lower_visible = s.lower_alarm_enabled
                upper_visible = s.upper_alarm_enabled
                lower = s.sensor.from_mbar(s.lower_alarm_mbar, s.unit)
                upper = s.sensor.from_mbar(s.upper_alarm_mbar, s.unit)
            elif s.channel_mode == ChannelMode.CUSTOM_ANALOG:
                lower_visible = s.lower_alarm_enabled
                upper_visible = s.upper_alarm_enabled
                lower, upper = s.custom_alarm_lower, s.custom_alarm_upper
            elif s.pump_alarm_parameter == s.pump_primary_param:
                lower_visible = s.lower_alarm_enabled
                upper_visible = s.upper_alarm_enabled
                lower, upper = s.pump_alarm_lower, s.pump_alarm_upper

        use_log = (
            s.channel_mode == ChannelMode.VACUUM_GAUGE
            and s.graph_y_scale == "log"
        )
        if use_log:
            if lower_visible and lower > 0:
                lower = math.log10(lower)
            else:
                lower_visible = False
            if upper_visible and upper > 0:
                upper = math.log10(upper)
            else:
                upper_visible = False

        self._alarm_line_actual = {}
        self._alarm_display_signature = None
        self.lower_line.setVisible(lower_visible)
        self.upper_line.setVisible(upper_visible)
        if lower_visible:
            self._alarm_line_actual["lower"] = lower
            self.lower_line.setValue(lower)
        if upper_visible:
            self._alarm_line_actual["upper"] = upper
            self.upper_line.setValue(upper)
        self.alarm_graph_hint.hide()

    def _update_elapsed_axis(
        self,
        elapsed_seconds: float,
        *,
        force: bool = False,
    ) -> None:
        changed = self.elapsed_axis.set_elapsed_seconds(
            elapsed_seconds
        )

        if changed or force:
            self.graph.setLabel(
                "bottom",
                "Elapsed time",
                units=self.elapsed_axis.display_unit,
                color=self.graph_label_color,
                **{"font-size": "9pt"},
            )

    def set_graph_background(
        self,
        color: str,
        text_color: str | None = None,
        label_color: str | None = None,
    ) -> None:
        """
        Apply graph text/grid colors while keeping the plot itself transparent.

        The surrounding ChannelPanel provides the visual background so the
        graph does not look like a separate rectangular card.
        """

        self.graph.setBackground(None)
        self.graph.setStyleSheet(
            "background: transparent; border: none;"
        )

        viewport = self.graph.viewport()
        if viewport is not None:
            viewport.setAutoFillBackground(False)
            viewport.setStyleSheet(
                "background: transparent; border: none;"
            )

        self.graph_label_color = (
            label_color
            or text_color
            or "#9ca5ae"
        )
        axis_text_color = (
            text_color
            or self.graph_label_color
        )

        for axis_name in ("left", "bottom"):
            axis = self.graph.getAxis(axis_name)
            axis.setTextPen(pg.mkPen(axis_text_color))
            axis.setPen(
                pg.mkPen(
                    self.graph_label_color,
                    width=1,
                )
            )

        self.graph.showGrid(
            x=True,
            y=True,
            alpha=0.18,
        )

        self.refresh_configuration()
        self._update_elapsed_axis(
            self.state.graph_elapsed(),
            force=True,
        )

    def reset_graph_view(self) -> None:
        """Reset viewport animation after the graph data itself is reset."""

        self._target_y_range = None
        self._current_y_range = None
        self._last_render_time = time.monotonic()
        self.curve.setData([], [], connect="finite")
        self.render_graph(force=True)



    def update_graph_data(self) -> None:
        """Push only the visible time window to pyqtgraph.

        Raw samples remain in ChannelState for the full one-hour live buffer.
        Rendering is deliberately skipped while a modal dialog is open because
        the graph is then hidden behind that dialog.
        """

        if QApplication.activeModalWidget() is not None:
            return
        if not self.isVisible() or self.stack.currentIndex() != 0:
            return

        s = self.state
        elapsed = s.graph_elapsed()
        window = graph_window_seconds(s.graph_time_mode) or 3600.0
        cutoff = max(0.0, elapsed - window)

        recent_times: list[float] = []
        recent_values: list[float] = []
        for sample_time, value in zip(
            reversed(s.times),
            reversed(s.pressures),
        ):
            if sample_time < cutoff:
                break
            recent_times.append(float(sample_time))
            recent_values.append(float(value))

        recent_times.reverse()
        recent_values.reverse()

        use_log = (
            s.channel_mode == ChannelMode.VACUUM_GAUGE
            and s.graph_y_scale == "log"
        )
        if use_log:
            display_values = [
                value
                if math.isfinite(value) and value > 0
                else float("nan")
                for value in recent_values
            ]
        else:
            display_values = recent_values

        self.curve.setData(
            recent_times,
            display_values,
            connect="finite",
        )

        if not s.auto_scale:
            self._target_y_range = None
            return

        visible_values = [
            value
            for value in recent_values
            if math.isfinite(value)
        ]

        if use_log:
            scale_values = [
                math.log10(value)
                for value in visible_values
                if value > 0
            ]
        else:
            scale_values = visible_values

        measured_range = padded_finite_range(
            scale_values,
            padding_fraction=0.08,
        )
        self._target_y_range, _ = scale_with_alarm_limits(
            measured_range, list(self._alarm_line_actual.items()),
        )



    def render_graph(self, *, force: bool = False) -> None:
        """Animate graph axes independently from the measurement timer."""

        s = self.state
        now = time.monotonic()
        elapsed = s.graph_elapsed()
        delta = max(0.0, now - self._last_render_time)
        self._last_render_time = now

        self._update_elapsed_axis(elapsed)
        self.graph.enableAutoRange(axis="x", enable=False)

        window = graph_window_seconds(s.graph_time_mode) or 3600.0
        left = max(0.0, elapsed - window)
        right = max(30.0, elapsed)
        self.graph.setXRange(left, right, padding=0)

        if not s.auto_scale:
            self._render_alarm_limit_markers()
            return

        self.graph.enableAutoRange(axis="y", enable=False)
        if self._target_y_range is None:
            self._render_alarm_limit_markers()
            return

        if force or self._current_y_range is None:
            self._current_y_range = self._target_y_range
        else:
            self._current_y_range = smooth_range(
                self._current_y_range,
                self._target_y_range,
                delta,
                time_constant_seconds=0.28,
            )

        if self._current_y_range is not None:
            lower, upper = self._current_y_range
            self.graph.setYRange(lower, upper, padding=0)
        self._render_alarm_limit_markers()

    def _render_alarm_limit_markers(self) -> None:
        """Display far-off alarm thresholds at graph edges, explicitly labeled."""
        try:
            bounds = self.graph.getPlotItem().vb.viewRange()[1]
            low, high = sorted(float(x) for x in bounds)
        except (IndexError, ValueError, AttributeError):
            return
        if not (math.isfinite(low) and math.isfinite(high)) or high <= low:
            return
        signature = (round(low, 8), round(high, 8),
                     tuple(sorted(self._alarm_line_actual.items())))
        if signature == self._alarm_display_signature:
            return
        self._alarm_display_signature = signature
        messages = []
        for name, line in (("lower", self.lower_line), ("upper", self.upper_line)):
            value = self._alarm_line_actual.get(name)
            if value is None:
                line.setVisible(False)
                continue
            direction = ""
            position = value
            if value < low:
                direction = "below"
                position = low + (high - low) * 0.015
            elif value > high:
                direction = "above"
                position = high - (high - low) * 0.015
            if direction:
                label = name.upper()
                messages.append(f"{label} limit {direction} displayed range")
            line.setValue(position)
            line.setVisible(True)
        message = "   |   ".join(messages)
        self.alarm_graph_hint.setText(message)
        self.alarm_graph_hint.setVisible(bool(message))


    def _set_warning_property(self, active: bool | str) -> None:
        if active is True:
            warning_type = "error"
        elif isinstance(active, str):
            warning_type = active
        else:
            warning_type = "none"

        if warning_type == self._warning_type:
            return
        self._warning_type = warning_type

        for widget in (self.pressure_label, self.big_pressure):
            widget.setProperty("warningType", warning_type)
            widget.style().unpolish(widget)
            widget.style().polish(widget)


    def _set_pressure_message_mode(self, active: bool) -> None:
        active = bool(active)
        if active == self._message_mode:
            return
        self._message_mode = active
        for widget in (self.pressure_label, self.big_pressure):
            widget.setProperty("message", active)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        self.big_pressure.request_fit()


    def _show_alarm_banner(self) -> None:
        s = self.state
        runtime = s.alarm_runtime

        if not s.active_alarm_kind or runtime.dismissed:
            self._alarm_visual_signature = None
            self.alarm_container.hide()
            return

        alarm_type = (
            "low"
            if s.active_alarm_kind == AlarmKind.LOW
            else (
                "error"
                if s.active_alarm_kind == AlarmKind.ERROR
                else "high"
            )
        )
        label_text = s.active_alarm_text + (
            " · ACKNOWLEDGED"
            if runtime.acknowledged
            else ""
        )
        if self.alarm_banner.text() != label_text:
            self.alarm_banner.setText(label_text)

        signature = (alarm_type, bool(runtime.acknowledged))
        if signature != self._alarm_visual_signature:
            self._alarm_visual_signature = signature
            self.alarm_container.setProperty("alarmType", alarm_type)
            self.alarm_container.setProperty(
                "acknowledged",
                runtime.acknowledged,
            )
            self.ack_alarm_button.setEnabled(
                not runtime.acknowledged
            )
            self.ack_alarm_button.setText(
                "Acknowledged"
                if runtime.acknowledged
                else "Acknowledge"
            )
            for widget in (
                self.alarm_container,
                self.alarm_banner,
                self.ack_alarm_button,
                self.dismiss_alarm_button,
            ):
                widget.style().unpolish(widget)
                widget.style().polish(widget)

        self.alarm_container.show()
        self._set_warning_property(alarm_type)

    def refresh_alarm_ui(self) -> None:
        if self.state.status == MeasurementStatus.OK:
            self._set_warning_property(False)
            self._show_alarm_banner()
        elif self.state.alarm_runtime.dismissed:
            self.alarm_container.hide()

    @staticmethod
    def _generic_number(value: float) -> str:
        if value == 0:
            return "0"
        if abs(value) >= 1e5 or abs(value) < 1e-3:
            return f"{value:.3e}"
        if abs(value) >= 1000:
            return f"{value:.0f}"
        if abs(value) >= 100:
            return f"{value:.1f}"
        return f"{value:.3f}".rstrip("0").rstrip(".")

    def _set_gas_correction_display(self, pressure_valid: bool) -> None:
        s = self.state
        reference_gas = s.sensor.data.get("gas_calibration", {}).get(
            "reference_gas", "Air"
        )
        text, description = format_gas_correction(
            gas=s.gas,
            factor=s.factor,
            defined=s.factor_defined,
            region=s.region,
            reference_gas=reference_gas,
            pressure_valid=pressure_valid,
        )
        self.calibration_value.setText(text)
        self.calibration_value.setToolTip(description)
        self.gas_card.setToolTip(description)

    def show_valid(self) -> None:
        s = self.state
        self._set_warning_property(False)
        self._set_pressure_message_mode(False)
        detail_parts = []
        if s.channel_mode == ChannelMode.VACUUM_GAUGE:
            value_text = f"{s.corrected:.3e}"
            self.pressure_label.setText(f"{value_text} {s.unit}")
            self.big_pressure.setText(value_text)
            self.big_inline_unit.hide(); self.big_unit.show(); self.big_unit.setText(s.unit)
            if s.show_sensor_voltage and s.measurement_source == "analog":
                detail_parts.append(f"Sensor voltage: {s.sensor_voltage:.4f} V")
            if s.show_uncorrected_pressure:
                detail_parts.append(f"Uncorrected: {s.indicated:.3e} {s.unit}")
            if s.measurement_source == "rs232" and s.serial_info.get("warnings"):
                detail_parts.append("Warning: " + "; ".join(s.serial_info["warnings"]))
            self.gas_value.setText(s.gas)
            self._set_gas_correction_display(pressure_valid=True)
        elif s.channel_mode == ChannelMode.CUSTOM_ANALOG:
            value_text = self._generic_number(float(s.current_value))
            self.pressure_label.setText(f"{value_text} {s.custom_unit}")
            self.big_pressure.setText(value_text)
            self.big_inline_unit.hide(); self.big_unit.show(); self.big_unit.setText(s.custom_unit)
            if s.show_sensor_voltage:
                detail_parts.append(f"Sensor voltage: {s.sensor_voltage:.4f} V")
        else:
            meta = s.window.rs485_parameter_meta(s, s.pump_primary_param)
            value_text = s.window.format_rs485_value(s.current_value, meta, include_unit=False)
            unit_text = str(meta.get("unit", ""))
            self.pressure_label.setText(s.window.format_rs485_value(s.current_value, meta, include_unit=True))
            self.big_pressure.setText(value_text); self.big_unit.hide(); self.big_inline_unit.setText(unit_text); self.big_inline_unit.setVisible(bool(unit_text))
            if s.show_rs485_status:
                detail_parts.append(s.rs485_device_name or "RS485 device")
            if s.show_rs485_address:
                address = f"{s.rs485_address:03d}" if s.rs485_address is not None else "—"
                detail_parts.append(f"RS485 address {address}")
            if s.primary_cached:
                detail_parts.append(f"CACHED · last received {s.rs485_value_age(s.pump_primary_param):.1f} s ago")
                self._set_warning_property("warning")
            # Detailed Edwards control/state/status/warning/fault diagnostics
            # belong in Edwards Advanced, not in the compact dashboard.
            if meta.get("control"):
                detail_parts.append("Tap value to change setpoint")
            self._refresh_pump_cards()
            self._refresh_pump_controls()
        detail_text = " · ".join(detail_parts)
        self.big_detail.setText(detail_text); self.details_label.setText(detail_text)
        self.big_detail.setVisible(bool(detail_text)); self.details_label.setVisible(bool(detail_text))
        self._show_alarm_banner()

    def show_out_of_range(self) -> None:
        s = self.state
        self.big_inline_unit.hide()
        self._set_warning_property(True)
        self._set_pressure_message_mode(True)
        self.pressure_label.setText("OUTSIDE SENSOR RANGE")
        self.big_pressure.setText("OUTSIDE SENSOR RANGE")
        self.big_unit.setText("")
        lower, upper = s.sensor.pressure_limits_mbar()
        range_text = f"{lower:.3e} to {upper:.3e} mbar"
        self.big_detail.setText(f"Extrapolated pressure: {s.indicated:.3e} {s.unit}\nSpecified range: {range_text}")
        if s.measurement_source == "rs232":
            self.details_label.setText(
                f"Calculated pressure: {s.indicated:.3e} {s.unit} | "
                f"Specified range: {range_text}"
            )
        else:
            self.details_label.setText(
                f"Calculated pressure: {s.indicated:.3e} {s.unit} | "
                f"Sensor voltage: {s.sensor_voltage:.4f} V | "
                f"Specified range: {range_text}"
            )
        self._set_gas_correction_display(pressure_valid=False)
        self.alarm_container.hide()

    def show_detection_problem(self, message: str, resistance_ohm: float | None) -> None:
        self._set_warning_property(True)
        self.big_inline_unit.hide()
        self._set_pressure_message_mode(True)
        self.pressure_label.setText(message)
        self.big_pressure.setText(message)
        self.big_unit.setText("")
        ident = "Identification: open / unavailable" if resistance_ohm is None else f"Identification: {resistance_ohm/1000:.2f} kΩ"
        self.big_detail.setText(ident)
        self.details_label.setText(ident)
        self._set_gas_correction_display(pressure_valid=False)
        self.alarm_container.hide()
        self.refresh_configuration()

    def show_no_gauge(self) -> None:
        self._set_warning_property(True)
        self.big_inline_unit.hide()
        self._set_pressure_message_mode(True)
        self.pressure_label.setText("NO GAUGE CONNECTED")
        self.big_pressure.setText("NO GAUGE CONNECTED")
        self.big_unit.setText("")
        self.big_detail.setText("No valid sensor signal")
        self.details_label.setText(f"Sensor voltage: {self.state.sensor_voltage:.4f} V")
        self._set_gas_correction_display(pressure_valid=False)
        self.alarm_container.hide()

    def show_message(self, message: str, detail: str = "") -> None:
        self._set_warning_property(True)
        if self.state.channel_mode == ChannelMode.RS485_DEVICE:
            self._refresh_pump_controls()
        self.big_inline_unit.hide()
        self._set_pressure_message_mode(True)
        self.pressure_label.setText(message)
        self.big_pressure.setText(message)
        self.big_unit.setText("")
        self.details_label.setText(detail)
        self.big_detail.setText(detail)
        if self.state.channel_mode == ChannelMode.VACUUM_GAUGE:
            self._set_gas_correction_display(pressure_valid=False)
        self.alarm_container.hide()


class CollapsibleSection(QWidget):
    def __init__(self, title: str, expanded: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._title = title
        self.header = QPushButton()
        self.header.setObjectName("collapsibleHeader")
        self.header.setCheckable(True)
        self.header.clicked.connect(self.set_expanded)
        self.body = QFrame()
        self.body.setObjectName("collapsibleBody")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(12, 10, 12, 12)
        self.body_layout.setSpacing(8)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.header)
        layout.addWidget(self.body)
        self.set_expanded(expanded)

    def set_expanded(self, expanded: bool) -> None:
        self.header.blockSignals(True)
        self.header.setChecked(expanded)
        self.header.blockSignals(False)
        self.body.setVisible(expanded)
        self.header.setText(f"{'▾' if expanded else '▸'}  {self._title}")


class ProfileManagerDialog(QDialog):
    def __init__(self, channel_widget: "ChannelSettingsWidget", kind: str) -> None:
        super().__init__(channel_widget)
        self.channel_widget = channel_widget
        self.window = channel_widget.window
        self.kind = kind
        self.setWindowTitle("Custom sensor profiles" if kind == "custom" else "RS485 device profiles")
        self.resize(700, 300)
        root = QVBoxLayout(self)
        self.combo = QComboBox()
        root.addWidget(self.combo)
        row = QHBoxLayout()
        self.create_button = QPushButton("Create")
        self.rename_button = QPushButton("Rename")
        self.duplicate_button = QPushButton("Duplicate")
        self.delete_button = QPushButton("Delete")
        self.import_button = QPushButton("Import")
        self.export_button = QPushButton("Export")
        for button in (self.create_button, self.rename_button, self.duplicate_button, self.delete_button, self.import_button, self.export_button):
            row.addWidget(button)
        root.addLayout(row)
        note = QLabel("Profiles are stored as JSON files and can be imported or exported for backup and sharing.")
        note.setWordWrap(True)
        root.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.create_button.setVisible(kind == "custom")
        self.create_button.clicked.connect(self.create_profile)
        self.rename_button.clicked.connect(self.rename_profile)
        self.duplicate_button.clicked.connect(self.duplicate_profile)
        self.delete_button.clicked.connect(self.delete_profile)
        self.import_button.clicked.connect(self.import_profile)
        self.export_button.clicked.connect(self.export_profile)
        self.refresh()

    @staticmethod
    def _safe_key(name: str) -> str:
        return re.sub(r"[^A-Za-z0-9_-]+", "_", name.strip()).strip("_") or "profile"

    def selected_key(self) -> str | None:
        value = self.combo.currentData()
        return None if value is None else str(value)

    def refresh(self, selected: str | None = None) -> None:
        self.combo.clear()
        if self.kind == "custom":
            items = [(key, str(data.get("name", key))) for key, data in self.window.custom_sensor_profiles.items()]
        else:
            items = [(key, profile.name) for key, profile in self.window.rs485_profiles.items()]
        for key, name in sorted(items, key=lambda item: item[1].lower()):
            self.combo.addItem(name, key)
        if selected is not None:
            index = self.combo.findData(selected)
            if index >= 0:
                self.combo.setCurrentIndex(index)
        enabled = self.combo.count() > 0
        for button in (self.rename_button, self.duplicate_button, self.delete_button, self.export_button):
            button.setEnabled(enabled)

    def create_profile(self) -> None:
        suggested = self.channel_widget.custom_name_edit.text().strip() or "Custom sensor"
        name, ok = QInputDialog.getText(self, "Create profile", "Profile name:", text=suggested)
        if not ok or not name.strip():
            return
        try:
            key = self.window.save_custom_sensor_profile(self.channel_widget.custom_profile_payload(name.strip()))
        except Exception as exc:
            QMessageBox.critical(self, "Profile", str(exc)); return
        self.channel_widget.refresh_custom_profile_combo(key)
        self.refresh(key)

    def rename_profile(self) -> None:
        key = self.selected_key()
        if key is None:
            return
        if self.kind == "custom":
            document = dict(self.window.custom_sensor_profiles[key])
        else:
            document = json.loads(json.dumps(self.window.rs485_profiles[key].data))
        current = str(document.get("name", key))
        name, ok = QInputDialog.getText(self, "Rename profile", "Display name:", text=current)
        if not ok or not name.strip():
            return
        document["name"] = name.strip()
        try:
            if self.kind == "custom":
                self.window.save_custom_sensor_profile(document, key_override=key)
                self.channel_widget.refresh_custom_profile_combo(key)
            else:
                self.window.save_rs485_profile_document(document, key_override=key)
                self.channel_widget.populate_pump_choices()
        except Exception as exc:
            QMessageBox.critical(self, "Profile", str(exc)); return
        self.refresh(key)

    def duplicate_profile(self) -> None:
        key = self.selected_key()
        if key is None:
            return
        if self.kind == "custom":
            document = dict(self.window.custom_sensor_profiles[key])
        else:
            document = json.loads(json.dumps(self.window.rs485_profiles[key].data))
        base = str(document.get("name", key))
        name, ok = QInputDialog.getText(self, "Duplicate profile", "New profile name:", text=f"{base} Copy")
        if not ok or not name.strip():
            return
        document["name"] = name.strip()
        try:
            if self.kind == "custom":
                new_key = self.window.save_custom_sensor_profile(document)
                self.channel_widget.refresh_custom_profile_combo(new_key)
            else:
                document["key"] = self._safe_key(name.strip())
                new_key = self.window.save_rs485_profile_document(document)
                self.channel_widget.populate_pump_choices()
        except Exception as exc:
            QMessageBox.critical(self, "Profile", str(exc)); return
        self.refresh(new_key)

    def delete_profile(self) -> None:
        key = self.selected_key()
        if key is None:
            return
        if self.kind == "rs485" and len(self.window.rs485_profiles) <= 1:
            QMessageBox.warning(self, "RS485 profile", "At least one RS485 device profile must remain installed.")
            return
        if QMessageBox.question(self, "Delete profile?", "Delete the selected saved profile?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return
        try:
            if self.kind == "custom":
                self.window.delete_custom_sensor_profile(key)
                self.channel_widget.refresh_custom_profile_combo()
            else:
                self.window.delete_rs485_profile(key)
                self.channel_widget.populate_pump_choices()
        except Exception as exc:
            QMessageBox.critical(self, "Profile", str(exc)); return
        self.refresh()

    def import_profile(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Import profile", str(BASE_DIR), "JSON files (*.json)")
        if not filename:
            return
        try:
            document = json.loads(Path(filename).read_text(encoding="utf-8"))
            if self.kind == "custom":
                document = validate_custom_sensor_profile_document(document, fallback_name=Path(filename).stem)
                key = self.window.save_custom_sensor_profile(document)
                self.channel_widget.refresh_custom_profile_combo(key)
            else:
                key, document = validate_rs485_profile_document(document, fallback_key=Path(filename).stem)
                key = self.window.save_rs485_profile_document(document, key_override=key)
                self.channel_widget.populate_pump_choices()
        except Exception as exc:
            QMessageBox.critical(self, "Import profile", f"Could not import profile:\n{exc}"); return
        self.refresh(key)

    def export_profile(self) -> None:
        key = self.selected_key()
        if key is None:
            return
        document = self.window.custom_sensor_profiles[key] if self.kind == "custom" else self.window.rs485_profiles[key].data
        filename, _ = QFileDialog.getSaveFileName(self, "Export profile", str(BASE_DIR / f"{key}.json"), "JSON files (*.json)")
        if not filename:
            return
        if not filename.lower().endswith(".json"):
            filename += ".json"
        try:
            Path(filename).write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(self, "Export profile", str(exc))


class PfeifferAdvancedDialog(QDialog):
    """On-demand access to detailed TC400 diagnostics and infrequent settings."""

    def __init__(self, window: "GaugeController", parent: QWidget | None = None) -> None:
        super().__init__(parent if parent is not None else window)
        self.window = window
        self.state = window.channels[1]
        self.profile = window.rs485_profile(self.state)
        self.pending = None
        self.read_queue: list[int] = []
        self.row_for_parameter: dict[int, int] = {}

        self.setWindowTitle("Pfeiffer Advanced")
        self.resize(760, 560)
        root = QVBoxLayout(self)

        note = QLabel(
            "Detailed status, service and configuration values are kept here so the normal "
            "Channel 2 dashboard remains focused on live operating data. Values are read only "
            "when this dialog is refreshed."
        )
        note.setWordWrap(True)
        root.addWidget(note)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        readings = QWidget()
        readings_layout = QVBoxLayout(readings)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Parameter", "Value", "Purpose"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        readings_layout.addWidget(self.table, 1)
        self.refresh_button = QPushButton("Refresh advanced values")
        self.refresh_button.clicked.connect(self.refresh_values)
        readings_layout.addWidget(self.refresh_button)
        self.tabs.addTab(readings, "Diagnostics / service")

        settings = QWidget()
        settings_layout = QVBoxLayout(settings)
        settings_form = QFormLayout()
        self.setting_combo = QComboBox()
        settings_form.addRow("Advanced setting:", self.setting_combo)
        settings_layout.addLayout(settings_form)
        self.edit_button = QPushButton("Edit selected setting")
        self.edit_button.clicked.connect(self.edit_selected)
        settings_layout.addWidget(self.edit_button)
        settings_note = QLabel(
            "Frequently used controls stay on the main display: Start/Stop, Standby/Full Speed, "
            "rotation-speed setpoint and standby-speed setpoint. Less frequently used controls "
            "such as heating, venting, gas mode, run-up settings and speed switchpoints are here."
        )
        settings_note.setWordWrap(True)
        settings_layout.addWidget(settings_note)
        settings_layout.addStretch(1)
        self.tabs.addTab(settings, "Advanced settings")

        self.status = QLabel()
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        root.addWidget(close)

        self._build_rows()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(100)
        self.refresh_values()

    def _connected(self) -> bool:
        return bool(
            self.state.channel_mode == ChannelMode.RS485_DEVICE
            and self.state.rs485_protocol == "pfeiffer_vacuum"
            and self.state.rs485_connected
            and self.state.rs485_address is not None
        )

    def _advanced_parameters(self) -> list[int]:
        if self.profile is None:
            return []
        return self.profile.parameters_for_scope("advanced")

    def _build_rows(self) -> None:
        self.table.setRowCount(0)
        self.row_for_parameter.clear()
        self.setting_combo.clear()
        if self.profile is None:
            return
        for parameter in self._advanced_parameters():
            meta = self.profile.parameters[parameter]
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.row_for_parameter[parameter] = row
            self.table.setItem(row, 0, QTableWidgetItem(f"P{parameter:03d} · {meta.get('name', '')}"))
            self.table.setItem(row, 1, QTableWidgetItem("—"))
            purpose = "Advanced setting" if meta.get("control") else "Diagnostic / service value"
            self.table.setItem(row, 2, QTableWidgetItem(purpose))
            # P002 and P010/P023 have dedicated main-display controls and are not
            # repeated as generic Advanced setting entries.
            if meta.get("control") and parameter not in {2, 10, 23}:
                self.setting_combo.addItem(
                    f"{meta.get('name', f'P{parameter:03d}')} [P:{parameter:03d}]",
                    parameter,
                )

    def refresh_values(self) -> None:
        if not self._connected():
            self.status.setText("Pfeiffer device is not connected.")
            return
        if self.pending is not None:
            return
        self.read_queue = self._advanced_parameters()
        self.refresh_button.setEnabled(False)
        self.status.setText("Reading advanced device values…")

    def _render_value(self, parameter: int, value: Any) -> None:
        row = self.row_for_parameter.get(parameter)
        if row is None or self.profile is None:
            return
        meta = self.profile.parameters[parameter]
        text = self.window.format_rs485_value(value, meta)
        self.table.item(row, 1).setText(text)

    def tick(self) -> None:
        if self.pending is not None and self.pending[1].done():
            parameter, future = self.pending
            self.pending = None
            try:
                ok, value = future.result()
                if ok:
                    self.state.pump_values[parameter] = value
                    self.state.pump_value_times[parameter] = time.monotonic()
                    self._render_value(parameter, value)
                else:
                    row = self.row_for_parameter.get(parameter)
                    if row is not None:
                        self.table.item(row, 1).setText(f"Unavailable · {value}")
            except Exception as exc:
                row = self.row_for_parameter.get(parameter)
                if row is not None:
                    self.table.item(row, 1).setText(f"Unavailable · {exc}")

        if self.pending is None and self.read_queue and self._connected():
            parameter = self.read_queue.pop(0)
            meta = self.profile.parameters[parameter]
            address = int(self.state.rs485_address)
            data_type = int(meta.get("data_type", 1))
            self.pending = (
                parameter,
                self.window.rs485_worker.submit(
                    lambda p=parameter, dt=data_type, a=address:
                    self.window.rs485_port.read_parameter(a, p, dt)
                ),
            )

        if self.pending is None and not self.read_queue:
            self.refresh_button.setEnabled(True)
            if self.status.text().startswith("Reading"):
                self.status.setText("Advanced values updated.")

        self.edit_button.setEnabled(
            self._connected() and self.setting_combo.currentData() is not None
        )

    def edit_selected(self) -> None:
        parameter = self.setting_combo.currentData()
        if parameter is None:
            return
        parameter = int(parameter)
        if parameter not in self.state.pump_values:
            QMessageBox.information(
                self,
                "Read setting first",
                "Refresh the advanced values first so the current device setting is known.",
            )
            return
        self.window.edit_rs485_parameter(1, parameter)
        self.status.setText("Command queued. Refresh after the command is confirmed to read back the device value.")

    def reject(self) -> None:
        self.timer.stop()
        self.read_queue.clear()
        if self.pending is not None:
            self.pending[1].cancel()
            self.pending = None
        super().reject()


class DiagnosticsDialog(QDialog):
    def __init__(self, window: "GaugeController", parent: QWidget | None = None) -> None:
        super().__init__(parent if parent is not None else window)
        self.window = window
        self.setWindowTitle("Hardware Diagnostics")
        self.resize(720, 420)
        root = QVBoxLayout(self)
        group = QGroupBox("Hardware status")
        form = QFormLayout(group)
        self.labels = {}
        for key, title in (("ads", "ADS1115 U5/U7 (0x48/0x49):"), ("tmp", "TMP112 (0x4B):"), ("uart3", "UART3 / Channel 1:"), ("uart5", "UART5 / Channel 2:"), ("rs485", "RS485 direction / RTS5:"), ("buzzer", "Buzzer / GPIO19:"), ("fan", "Fan output / GPIO18:")):
            label = QLabel(); label.setWordWrap(True); self.labels[key] = label; form.addRow(title, label)
        root.addWidget(group)
        tests = QGroupBox("Output tests")
        row = QHBoxLayout(tests)
        buzzer = QPushButton("Test buzzer"); buzzer.clicked.connect(self.test_buzzer)
        fan = QPushButton("Test fan"); fan.clicked.connect(self.test_fan)
        refresh = QPushButton("Refresh"); refresh.clicked.connect(self.refresh)
        row.addWidget(buzzer); row.addWidget(fan); row.addStretch(); row.addWidget(refresh)
        root.addWidget(tests)
        note = QLabel("Diagnostics reuses the application's active hardware objects and does not open additional serial connections.")
        note.setWordWrap(True); root.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close); buttons.rejected.connect(self.reject); root.addWidget(buttons)
        self.refresh()

    def refresh(self) -> None:
        w = self.window
        if not w.hardware_mode:
            self.labels["ads"].setText("Simulation")
            self.labels["tmp"].setText("Simulation")
            self.labels["uart3"].setText(f"Simulation · {w.serial_ports[0].device}")
            self.labels["uart5"].setText(f"Simulation · {w.serial_ports[1].device}")
            self.labels["rs485"].setText("Simulation")
            self.labels["buzzer"].setText("Simulation")
            self.labels["fan"].setText(f"Simulation · {'ON' if w.fan_output.state else 'OFF'}")
            return
        self.labels["ads"].setText("OK" if getattr(w.source, "available", False) else f"Unavailable · {getattr(w.source, 'last_error', '')}")
        self.labels["tmp"].setText(f"OK · {w.temperature_text()}" if w.current_temperature_c is not None else f"Unavailable · {w.temperature_sensor.last_error}")
        for key, port in (("uart3", w.serial_ports[0]), ("uart5", w.serial_ports[1])):
            self.labels[key].setText(("Device present" if Path(port.device).exists() else "Device node not found") + f" · {port.device}")
        self.labels["rs485"].setText("Kernel RTS5 / GPIO15 · dtoverlay=uart5,rs485")
        self.labels["buzzer"].setText("GPIO initialized" if w.alarm_manager.buzzer.device is not None else f"Unavailable · {w.alarm_manager.buzzer.last_error or 'not initialized'}")
        self.labels["fan"].setText(("GPIO initialized" if w.fan_output.device is not None else f"Unavailable · {w.fan_output.last_error or 'not initialized'}") + f" · {'ON' if w.fan_output.state else 'OFF'}")

    def test_buzzer(self) -> None:
        self.window.alarm_manager.test(AlarmKind.HIGH, duration=1.5, buzzer=True, audio=False)

    def test_fan(self) -> None:
        previous = self.window.fan_output.state
        self.window.fan_output.set(True); self.refresh()
        QTimer.singleShot(1200, lambda: (self.window.fan_output.set(previous), self.refresh()))


class ChannelSettingsWidget(QWidget):
    def __init__(self, channel: ChannelState, profiles: dict[str, SensorProfile], reset_callback) -> None:
        super().__init__()
        self.channel = channel; self.profiles = profiles; self.window = channel.window; self.reset_callback = reset_callback
        self._accepted_mode = channel.channel_mode; self._last_pump_profile = channel.rs485_profile_key; self._alarm_ui_mode = None
        layout = QVBoxLayout(self); layout.setContentsMargins(4,4,4,4); layout.setSpacing(9)

        if self.window.recording:
            recording_lock_note = QLabel(
                "A recording is active. Measurement and alarm settings are "
                "locked until the recording is stopped; display and graph "
                "settings remain available."
            )
            recording_lock_note.setWordWrap(True)
            recording_lock_note.setObjectName("recordingLockNote")
            layout.addWidget(recording_lock_note)

        self.measurement_section = CollapsibleSection("Measurement", True)
        measurement_form = QFormLayout(); self.measurement_section.body_layout.addLayout(measurement_form)
        self.mode_combo = QComboBox(); self.mode_combo.addItem("Vacuum gauge", ChannelMode.VACUUM_GAUGE); self.mode_combo.addItem("Custom analog sensor", ChannelMode.CUSTOM_ANALOG)
        if channel.index == 1: self.mode_combo.addItem("RS485 device", ChannelMode.RS485_DEVICE)
        self.mode_combo.setCurrentIndex(max(0, self.mode_combo.findData(channel.channel_mode))); measurement_form.addRow("Use channel for:", self.mode_combo)

        # Vacuum measurement rows
        self.auto_detect_box = QCheckBox("Automatic gauge detection"); self.auto_detect_box.setChecked(channel.auto_detect)
        self.detected_gauge_label = QLabel(channel.detection_label); self.detected_gauge_label.setWordWrap(True)
        self.sensor_combo = QComboBox(); self.sensor_combo.addItems(profiles.keys()); self.sensor_combo.setCurrentText(channel.sensor.name)
        sensor_row = QWidget(); sr = QHBoxLayout(sensor_row); sr.setContentsMargins(0,0,0,0); sr.addWidget(self.sensor_combo,1); details=QPushButton("Details"); details.clicked.connect(self.show_sensor_details); sr.addWidget(details)
        self.ident_label = QLabel()
        self.source_combo = QComboBox(); self.source_combo.addItem("Analog signal","analog"); self.source_combo.addItem("RS232","rs232"); self.source_combo.setCurrentIndex(max(0,self.source_combo.findData(channel.measurement_source)))
        self.unit_combo=QComboBox(); self.gas_combo=QComboBox()
        self.vacuum_rows=[]
        for label, widget in (("",self.auto_detect_box),("Detected gauge:",self.detected_gauge_label),("Sensor type:",sensor_row),("Identification:",self.ident_label),("Measurement source:",self.source_combo),("Pressure unit:",self.unit_combo),("Measured gas:",self.gas_combo)):
            measurement_form.addRow(label,widget); self.vacuum_rows.append((measurement_form.labelForField(widget),widget))

        # Custom measurement rows
        self.custom_profile_combo=QComboBox(); self.manage_custom_profiles_button=QPushButton("Manage custom sensor profiles"); self.manage_custom_profiles_button.clicked.connect(lambda: ProfileManagerDialog(self,"custom").exec())
        profile_row=QWidget(); pr=QHBoxLayout(profile_row); pr.setContentsMargins(0,0,0,0); pr.addWidget(self.custom_profile_combo,1); pr.addWidget(self.manage_custom_profiles_button)
        self.custom_name_edit=QLineEdit(channel.custom_name); self.custom_unit_edit=QLineEdit(channel.custom_unit)
        self.mapping_combo=QComboBox(); self.mapping_combo.addItem("Linear, two calibration points","linear"); self.mapping_combo.addItem("Calibration table","table"); self.mapping_combo.addItem("Custom formula","formula"); self.mapping_combo.setCurrentIndex(max(0,self.mapping_combo.findData(channel.custom_mapping_mode)))
        self.v1_edit=TouchNumberLineEdit(f"{channel.custom_v1:g}", label="Calibration voltage 1"); self.y1_edit=TouchNumberLineEdit(f"{channel.custom_y1:g}", label="Calibration value 1"); self.v2_edit=TouchNumberLineEdit(f"{channel.custom_v2:g}", label="Calibration voltage 2"); self.y2_edit=TouchNumberLineEdit(f"{channel.custom_y2:g}", label="Calibration value 2")
        p1=QWidget(); p1l=QHBoxLayout(p1); p1l.setContentsMargins(0,0,0,0); p1l.addWidget(self.v1_edit); p1l.addWidget(QLabel("V →")); p1l.addWidget(self.y1_edit)
        p2=QWidget(); p2l=QHBoxLayout(p2); p2l.setContentsMargins(0,0,0,0); p2l.addWidget(self.v2_edit); p2l.addWidget(QLabel("V →")); p2l.addWidget(self.y2_edit)
        self.table_edit=QTextEdit(); self.table_edit.setPlainText(channel.custom_table); self.table_edit.setPlaceholderText("0, 0\n2, 8000\n5, 27000\n10, 60000")
        self.formula_edit=QLineEdit(channel.custom_formula); self.formula_edit.setPlaceholderText("Example: V * 6000")
        self.formula_help=QLabel("Use V for the reconstructed sensor voltage in volts. Allowed functions: log10, ln, exp, sqrt, abs."); self.formula_help.setWordWrap(True)
        self.custom_rows=[]
        for label,widget in (("Saved sensor profile:",profile_row),("Value name:",self.custom_name_edit),("Unit:",self.custom_unit_edit),("Mapping:",self.mapping_combo),("Calibration point 1:",p1),("Calibration point 2:",p2),("Calibration table:",self.table_edit),("Formula y(V):",self.formula_edit),("",self.formula_help)):
            measurement_form.addRow(label,widget); self.custom_rows.append((measurement_form.labelForField(widget),widget))

        # Optional calibration of the controller's analog-voltage measurement.
        # This is separate from a custom sensor's voltage-to-value mapping: it
        # corrects the PCB/ADC voltage measurement itself.
        self.analog_cal_section = CollapsibleSection("Analog voltage calibration", False)
        analog_cal_form = QFormLayout()
        self.analog_cal_section.body_layout.addLayout(analog_cal_form)
        self.analog_cal_enable = QCheckBox("Enable two-point calibration")
        self.analog_cal_enable.setChecked(channel.analog_calibration_enabled)
        analog_cal_form.addRow("", self.analog_cal_enable)

        self.analog_cal_m1_edit = TouchNumberLineEdit(f"{channel.analog_cal_measured_v1:.8g}", label="Measured voltage 1")
        self.analog_cal_r1_edit = TouchNumberLineEdit(f"{channel.analog_cal_reference_v1:.8g}", label="Reference voltage 1")
        self.analog_cal_m2_edit = TouchNumberLineEdit(f"{channel.analog_cal_measured_v2:.8g}", label="Measured voltage 2")
        self.analog_cal_r2_edit = TouchNumberLineEdit(f"{channel.analog_cal_reference_v2:.8g}", label="Reference voltage 2")
        self.analog_cal_capture1 = QPushButton("Capture mean (2 s)")
        self.analog_cal_capture2 = QPushButton("Capture mean (2 s)")
        self.analog_cal_capture1.clicked.connect(lambda: self.capture_analog_calibration_point(1))
        self.analog_cal_capture2.clicked.connect(lambda: self.capture_analog_calibration_point(2))

        point1 = QWidget(); point1_layout = QHBoxLayout(point1); point1_layout.setContentsMargins(0,0,0,0)
        point1_layout.addWidget(QLabel("Measured")); point1_layout.addWidget(self.analog_cal_m1_edit)
        point1_layout.addWidget(QLabel("V  →  reference")); point1_layout.addWidget(self.analog_cal_r1_edit)
        point1_layout.addWidget(QLabel("V")); point1_layout.addWidget(self.analog_cal_capture1)
        point2 = QWidget(); point2_layout = QHBoxLayout(point2); point2_layout.setContentsMargins(0,0,0,0)
        point2_layout.addWidget(QLabel("Measured")); point2_layout.addWidget(self.analog_cal_m2_edit)
        point2_layout.addWidget(QLabel("V  →  reference")); point2_layout.addWidget(self.analog_cal_r2_edit)
        point2_layout.addWidget(QLabel("V")); point2_layout.addWidget(self.analog_cal_capture2)
        analog_cal_form.addRow("Point 1:", point1)
        analog_cal_form.addRow("Point 2:", point2)
        self.analog_cal_status = QLabel()
        self.analog_cal_status.setWordWrap(True)
        analog_cal_form.addRow("", self.analog_cal_status)
        self.analog_capture_result = QLabel()
        self.analog_capture_result.setWordWrap(True)
        analog_cal_form.addRow("", self.analog_capture_result)
        self._capture_samples = []
        self._capture_point = None
        self._capture_timer = QTimer(self)
        self._capture_timer.setInterval(100)
        self._capture_timer.timeout.connect(self._capture_analog_sample)
        self.analog_cal_reset = QPushButton("Reset analog calibration")
        self.analog_cal_reset.clicked.connect(self.reset_analog_calibration)
        analog_cal_form.addRow("", self.analog_cal_reset)
        analog_cal_note = QLabel(
            "Applies only to analog measurements. The measured values are the uncalibrated "
            "external input voltages reconstructed from the differential ADS1115 reading. "
            "Enter the voltage from a trusted reference instrument/source as the reference value. "
            "RS232, RS485 and gauge-identification measurements are not changed."
        )
        analog_cal_note.setWordWrap(True)
        analog_cal_form.addRow("", analog_cal_note)

        # RS485 measurement rows
        self.pump_status_label=QLabel(); self.pump_status_label.setWordWrap(True); self.rs485_profile_label=QLabel(); self.rs485_profile_label.setWordWrap(True)
        self.manage_rs485_profiles_button=QPushButton("Manage RS485 device profiles"); self.manage_rs485_profiles_button.clicked.connect(lambda: ProfileManagerDialog(self,"rs485").exec())
        self.protocol_combo = QComboBox()
        self.protocol_combo.addItem("Pfeiffer Vacuum (monitor + control)", "pfeiffer_vacuum")
        self.protocol_combo.addItem("Edwards nXDS / nXR / nXL (monitor + control)", EDWARDS_PROTOCOL)
        self.protocol_combo.setCurrentIndex(max(0, self.protocol_combo.findData(channel.rs485_protocol)))
        self.address_mode_combo=QComboBox(); self.address_mode_combo.addItem("Automatic scan (001–255)","auto"); self.address_mode_combo.addItem("Manual address","manual"); self.address_mode_combo.setCurrentIndex(max(0,self.address_mode_combo.findData(channel.rs485_address_mode)))
        self.manual_address_edit=TouchNumberLineEdit(str(channel.rs485_manual_address), label="RS485 address"); self.scan_button=QPushButton("Scan / reconnect"); self.scan_button.clicked.connect(self.scan_from_settings)
        self.primary_combo=QComboBox(); self.secondary_combos=[QComboBox(),QComboBox(),QComboBox()]
        self.rs485_rows=[]
        items=[("Protocol:",self.protocol_combo),("Detected device:",self.pump_status_label),("Profile:",self.rs485_profile_label),("",self.manage_rs485_profiles_button),("Address:",self.address_mode_combo),("Manual address:",self.manual_address_edit),("",self.scan_button),("Primary value:",self.primary_combo)]
        items += [(f"Secondary value {i}:",combo) for i,combo in enumerate(self.secondary_combos,1)]
        for label,widget in items:
            measurement_form.addRow(label,widget); self.rs485_rows.append((measurement_form.labelForField(widget),widget))

        # Display section
        self.display_section=CollapsibleSection("Display",True); display_form=QFormLayout(); self.display_section.body_layout.addLayout(display_form)
        self.view_combo=QComboBox(); self.view_combo.addItem("Graph and value","graph"); self.view_combo.addItem("Large value only","value"); self.view_combo.setCurrentIndex(max(0,self.view_combo.findData(channel.view_mode)))
        self.pump_graph_box=QCheckBox("Show graph for primary value"); self.pump_graph_box.setChecked(channel.pump_show_graph)
        self.view_label=QLabel("Panel display:"); display_form.addRow(self.view_label,self.view_combo); display_form.addRow("",self.pump_graph_box)
        self.show_detection_box=QCheckBox("Gauge / detection status"); self.show_detection_box.setChecked(channel.show_detection)
        self.show_source_box=QCheckBox("Measurement source"); self.show_source_box.setChecked(channel.show_measurement_source)
        self.show_gas_box=QCheckBox("Measured gas & correction"); self.show_gas_box.setChecked(channel.show_gas or channel.show_calibration)
        self.show_sensor_voltage_box=QCheckBox("Sensor voltage"); self.show_sensor_voltage_box.setChecked(channel.show_sensor_voltage)
        self.show_uncorrected_box=QCheckBox("Uncorrected pressure"); self.show_uncorrected_box.setChecked(channel.show_uncorrected_pressure)
        self.show_rs485_status_box=QCheckBox("Device / connection status"); self.show_rs485_status_box.setChecked(channel.show_rs485_status)
        self.show_rs485_address_box=QCheckBox("RS485 address"); self.show_rs485_address_box.setChecked(channel.show_rs485_address)
        self.show_rs485_secondary_box=QCheckBox("Secondary value cards"); self.show_rs485_secondary_box.setChecked(channel.show_rs485_secondary)
        self.show_rs485_controls_box=QCheckBox("Pump control buttons on main display"); self.show_rs485_controls_box.setChecked(channel.show_rs485_controls)
        self.metadata_widgets=[self.show_detection_box,self.show_source_box,self.show_gas_box,self.show_sensor_voltage_box,self.show_uncorrected_box,self.show_rs485_status_box,self.show_rs485_address_box,self.show_rs485_secondary_box,self.show_rs485_controls_box]
        for widget in self.metadata_widgets: display_form.addRow("",widget)

        # V2.70: Analog filtering is a measurement setting, not a graph-only
        # setting. Keep it accessible even in the large-value-only view.
        self.analog_filter_combo = QComboBox()
        for label, value in (("Off (raw)", 0.0), ("Fast (0.5 s)", 0.5),
                             ("Normal (1 s)", 1.0), ("Smooth (2 s)", 2.0),
                             ("Very smooth (5 s)", 5.0)):
            self.analog_filter_combo.addItem(label, value)
        self.analog_filter_combo.setCurrentIndex(max(
            0, self.analog_filter_combo.findData(channel.analog_filter_seconds)))
        self.analog_filter_label = QLabel("Analog voltage smoothing:")
        measurement_form.addRow(self.analog_filter_label, self.analog_filter_combo)

        # Graph section
        graph_active=channel.pump_show_graph if channel.channel_mode==ChannelMode.RS485_DEVICE else channel.view_mode=="graph"
        self.graph_section=CollapsibleSection("Graph",graph_active); graph_form=QFormLayout(); self.graph_section.body_layout.addLayout(graph_form)
        self.graph_time_combo = QComboBox()
        for label, value in (
            ("Last 30 seconds", "30"),
            ("Last 1 minute", "60"),
            ("Last 5 minutes", "300"),
            ("Last 10 minutes", "600"),
            ("Last 30 minutes", "1800"),
            ("Last 1 hour", "3600"),
        ):
            self.graph_time_combo.addItem(label, value)
        self.graph_time_combo.setCurrentIndex(
            max(0, self.graph_time_combo.findData(channel.graph_time_mode))
        )
        self.graph_y_scale_combo = QComboBox()
        self.graph_y_scale_combo.addItem("Linear", "linear")
        self.graph_y_scale_combo.addItem("Logarithmic", "log")
        self.graph_y_scale_combo.setCurrentIndex(
            max(0, self.graph_y_scale_combo.findData(channel.graph_y_scale))
        )
        self.graph_y_scale_label = QLabel("Y-axis scale:")
        self.auto_scale_box=QCheckBox("Scale graph automatically"); self.auto_scale_box.setChecked(channel.auto_scale)
        self.color_combo=QComboBox(); [self.color_combo.addItem(c.capitalize(),c) for c in ["blue","green","purple","orange","red","white"]]; self.color_combo.setCurrentIndex(max(0,self.color_combo.findData(channel.curve_color)))
        reset=QPushButton("Reset graph"); reset.clicked.connect(reset_callback)
        graph_form.addRow("Time range:", self.graph_time_combo)
        graph_form.addRow(self.graph_y_scale_label, self.graph_y_scale_combo)
        graph_form.addRow("Curve color:", self.color_combo)
        graph_form.addRow("", self.auto_scale_box)
        graph_form.addRow("", reset)

        # Alarm section
        self.alarm_section=CollapsibleSection("Alarm",True); alarm_form=QFormLayout(); self.alarm_section.body_layout.addLayout(alarm_form)
        self.alarm_enabled=QCheckBox("Enable alarm"); self.alarm_enabled.setChecked(channel.alarm_enabled); alarm_form.addRow("",self.alarm_enabled)
        self.measurement_error_alarm_box = QCheckBox("Alarm on missing / invalid measurement")
        self.measurement_error_alarm_box.setChecked(channel.alarm_on_measurement_error)
        self.alarm_delay_edit = TouchNumberLineEdit(f"{channel.alarm_delay_seconds:g}", label="Alarm transition delay")
        self.alarm_hysteresis_edit = TouchNumberLineEdit(f"{channel.alarm_hysteresis_percent:g}", label="Alarm hysteresis")
        alarm_form.addRow("", self.measurement_error_alarm_box)
        alarm_form.addRow("Alarm transition delay (s):", self.alarm_delay_edit)
        alarm_form.addRow("Limit hysteresis (%):", self.alarm_hysteresis_edit)
        self.alarm_variable_combo=QComboBox(); self.lower_enabled=QCheckBox("Enable lower limit"); self.lower_enabled.setChecked(channel.lower_alarm_enabled); self.upper_enabled=QCheckBox("Enable upper limit"); self.upper_enabled.setChecked(channel.upper_alarm_enabled)
        self.lower_edit=TouchNumberLineEdit(label="Lower alarm limit"); self.upper_edit=TouchNumberLineEdit(label="Upper alarm limit"); self.lower_label=QLabel("Lower limit:"); self.upper_label=QLabel("Upper limit:")
        self.pump_error_alarm_box=QCheckBox("Alarm on device error code"); self.pump_error_alarm_box.setChecked(channel.pump_alarm_on_error); self.sound_enabled=QCheckBox("Play alarm sound"); self.sound_enabled.setChecked(channel.alarm_sound_enabled)
        self.alarm_detail_rows=[]
        for label,widget in (("Alarm variable:",self.alarm_variable_combo),("",self.lower_enabled),(self.lower_label,self.lower_edit),("",self.upper_enabled),(self.upper_label,self.upper_edit),("",self.pump_error_alarm_box),("",self.sound_enabled)):
            alarm_form.addRow(label,widget); self.alarm_detail_rows.append((label if isinstance(label,QLabel) else alarm_form.labelForField(widget),widget))

        # Advanced
        self.advanced_section=CollapsibleSection("Advanced",False)
        self.serial_group=QGroupBox("RS232 gauge control"); sl=QVBoxLayout(self.serial_group); self.serial_status_label=QLabel(); self.serial_status_label.setWordWrap(True); sl.addWidget(self.serial_status_label)
        self.serial_buttons={}
        rows=[(("Start Degas","degas_on"),("Stop Degas","degas_off")),(("Emission ON","emission_on"),("Emission OFF","emission_off")),(("Filament AUTO","filament_auto"),("Filament MAN","filament_manual")),(("Select filament 1","filament_1"),("Select filament 2","filament_2"))]
        for pair in rows:
            line=QHBoxLayout()
            for label,action in pair:
                b=QPushButton(label); b.clicked.connect(lambda checked=False,a=action:self.send_serial_command(a)); line.addWidget(b); self.serial_buttons[action]=b
            sl.addLayout(line)
        read=QPushButton("Read filament status"); read.clicked.connect(lambda:self.send_serial_command("read_filament_status")); sl.addWidget(read); self.serial_buttons["read_filament_status"]=read
        self.rs485_protocol_label=QLabel("Protocol driver: device-aware RS485 monitoring/control. Additional protocols can be added through device profiles/drivers."); self.rs485_protocol_label.setWordWrap(True)
        self.edwards_control_button = QPushButton("Open Edwards Advanced")
        self.edwards_control_button.clicked.connect(self.window.open_edwards_control)
        self.pfeiffer_advanced_button = QPushButton("Open Pfeiffer Advanced")
        self.pfeiffer_advanced_button.clicked.connect(self.window.open_pfeiffer_advanced)
        self.advanced_section.body_layout.addWidget(self.edwards_control_button)
        self.advanced_section.body_layout.addWidget(self.pfeiffer_advanced_button)
        self.advanced_section.body_layout.addWidget(self.serial_group); self.advanced_section.body_layout.addWidget(self.rs485_protocol_label)

        for section in (self.measurement_section,self.display_section,self.graph_section,self.alarm_section,self.advanced_section,self.analog_cal_section): layout.addWidget(section)
        layout.addStretch()
        self.sensor_combo.currentTextChanged.connect(self.populate_options); self.sensor_combo.currentTextChanged.connect(self.update_ident_label); self.auto_detect_box.toggled.connect(self.update_auto_detect_ui); self.source_combo.currentIndexChanged.connect(self.update_dynamic_ui); self.mapping_combo.currentIndexChanged.connect(self.update_mapping_ui); self.custom_profile_combo.currentIndexChanged.connect(self.load_custom_profile); self.address_mode_combo.currentIndexChanged.connect(self.update_address_ui); self.alarm_variable_combo.currentIndexChanged.connect(self.update_pump_alarm_labels); self.mode_combo.currentIndexChanged.connect(self.on_mode_changed); self.view_combo.currentIndexChanged.connect(self.update_dynamic_ui); self.pump_graph_box.toggled.connect(self.update_dynamic_ui); self.alarm_enabled.toggled.connect(self.update_dynamic_ui)
        self.protocol_combo.currentIndexChanged.connect(self.on_rs485_protocol_changed)
        self.analog_cal_enable.toggled.connect(self.update_analog_calibration_ui)
        for edit in (self.analog_cal_m1_edit, self.analog_cal_r1_edit, self.analog_cal_m2_edit, self.analog_cal_r2_edit):
            edit.textChanged.connect(self.update_analog_calibration_status)
        self.refresh_custom_profile_combo(); self.populate_options(channel.sensor.name); self.unit_combo.setCurrentText(channel.unit); self.gas_combo.setCurrentText(channel.gas); self.populate_pump_choices(); self.update_auto_detect_ui(); self.update_mapping_ui(); self.update_address_ui(); self.update_dynamic_ui(); self.update_analog_calibration_ui(); self.refresh_runtime_labels()
        # The RS232 status keeps changing while Settings is open. Show actual
        # confirmation here without requiring the dialog to be reopened.
        self._serial_status_timer = QTimer(self)
        self._serial_status_timer.timeout.connect(self.update_serial_group)
        self._serial_status_timer.start(500)

    @staticmethod
    def _set_rows_visible(rows, visible: bool) -> None:
        for label,widget in rows:
            if label is not None: label.setVisible(visible)
            widget.setVisible(visible)

    def on_mode_changed(self) -> None:
        new=self.mode_combo.currentData(); previous=self._accepted_mode
        if new==previous: self.update_dynamic_ui(); return
        if new==ChannelMode.CUSTOM_ANALOG: title="Use custom analog sensor?"; body="Custom analog mode supports sensor signals from 0 to 10 V only. Do not apply a voltage above 10 V to the channel input. Continue?"
        elif new==ChannelMode.RS485_DEVICE: title="Switch channel 2 to RS485 device mode?"; body="Power off the controller and connected device before moving the three communication jumpers. Move all three jumpers to the RS485 position and verify the pinout. Continue?"
        elif previous==ChannelMode.RS485_DEVICE: title="Leave RS485 mode?"; body="Before using channel 2 for a vacuum gauge, power off the controller and connected device and move all three communication jumpers back to the gauge position. Continue?"
        else: title="Change channel mode?"; body="Apply this channel-mode change?"
        if QMessageBox.warning(self,title,body,QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)!=QMessageBox.StandardButton.Yes:
            self.mode_combo.blockSignals(True); self.mode_combo.setCurrentIndex(self.mode_combo.findData(previous)); self.mode_combo.blockSignals(False); return
        self._accepted_mode=new; self._alarm_ui_mode=None; self.update_dynamic_ui()

    def capture_analog_calibration_point(self, point: int) -> None:
        if self.window.recording or self._capture_timer.isActive():
            return
        self._capture_point = point
        self._capture_samples = []
        self._capture_timestamp = None
        self._capture_start = time.monotonic()
        self._capture_deadline = self._capture_start + 2.0
        self.analog_cal_capture1.setEnabled(False)
        self.analog_cal_capture2.setEnabled(False)
        self.analog_capture_result.setText("Capturing fresh ADC readings for 2 s…")
        self._capture_timer.start()
        self._capture_analog_sample()

    def _capture_analog_sample(self) -> None:
        if self.window.recording or not self.analog_cal_enable.isChecked():
            self._capture_timer.stop()
            self.analog_capture_result.setText("Capture cancelled.")
            self.update_analog_calibration_ui()
            return
        try:
            source = self.window.source
            if hasattr(source, "reader"):
                values, timestamp = source.reader.get_snapshot()
                voltage = values[self.channel.adc_channel]
            else:
                voltage = source.read_adc_voltage(self.channel.adc_channel)
                timestamp = time.monotonic()
            value = voltage * self.window.divider_multiplier
            if not math.isfinite(value) or not -0.05 <= value <= 10.05:
                raise ValueError("Raw input is outside 0–10 V.")
            # Count each ADC snapshot once, even if the UI refreshes faster.
            if timestamp >= self._capture_start and timestamp != self._capture_timestamp:
                self._capture_samples.append(value)
                self._capture_timestamp = timestamp
        except Exception as exc:
            self._capture_timer.stop()
            self.analog_capture_result.setText(f"Capture failed: {exc}")
            self.update_analog_calibration_ui()
            return
        if time.monotonic() < self._capture_deadline:
            return
        self._capture_timer.stop()
        count = len(self._capture_samples)
        if count < 3:
            self.analog_capture_result.setText("Capture failed: fewer than three fresh samples.")
        else:
            mean = sum(self._capture_samples) / count
            std = math.sqrt(sum((v - mean) ** 2 for v in self._capture_samples) / (count - 1))
            target = self.analog_cal_m1_edit if self._capture_point == 1 else self.analog_cal_m2_edit
            target.setText(f"{mean:.8f}")
            self.analog_capture_result.setText(
                f"Point {self._capture_point}: {count} fresh samples · mean {mean:.6f} V · "
                f"standard deviation {std * 1000:.3f} mV" +
                (" · Unstable source: repeat after settling." if std > 0.002 else "")
            )
        self.update_analog_calibration_ui()

    def reset_analog_calibration(self) -> None:
        if self.window.recording:
            return
        self._capture_timer.stop()
        self.analog_cal_enable.setChecked(False)
        for edit, value in zip((self.analog_cal_m1_edit, self.analog_cal_r1_edit,
                                self.analog_cal_m2_edit, self.analog_cal_r2_edit), (0, 0, 10, 10)):
            edit.setText(str(value))
        self.analog_capture_result.setText("Calibration reset. Apply to save.")
        self.update_analog_calibration_ui()

    def analog_calibration_values(self) -> tuple[float, float, float, float]:
        return tuple(
            float(edit.text())
            for edit in (
                self.analog_cal_m1_edit,
                self.analog_cal_r1_edit,
                self.analog_cal_m2_edit,
                self.analog_cal_r2_edit,
            )
        )

    def update_analog_calibration_status(self) -> None:
        try:
            m1, r1, m2, r2 = self.analog_calibration_values()
            gain, offset = validate_analog_calibration(m1, r1, m2, r2)
            live = self.channel.raw_sensor_voltage
            live_text = (
                f" · live uncalibrated: {float(live):.6f} V"
                if isinstance(live, (int, float)) and math.isfinite(float(live))
                else ""
            )
            warning = " · WARNING: unusually large correction" if abs(gain - 1) > 0.1 or abs(offset) > 0.1 else ""
            self.analog_cal_status.setText(
                f"Correction: Vcal = {gain:.9g} × Vraw {offset:+.9g} V{live_text}{warning}"
            )
        except Exception as exc:
            self.analog_cal_status.setText(f"Calibration not valid: {exc}")

    def update_analog_calibration_ui(self) -> None:
        enabled = self.analog_cal_enable.isChecked() and not self.window.recording
        for widget in (
            self.analog_cal_m1_edit, self.analog_cal_r1_edit,
            self.analog_cal_m2_edit, self.analog_cal_r2_edit,
            self.analog_cal_capture1, self.analog_cal_capture2,
        ):
            widget.setEnabled(enabled)
        if self._capture_timer.isActive():
            self.analog_cal_capture1.setEnabled(False)
            self.analog_cal_capture2.setEnabled(False)
        self.analog_cal_reset.setEnabled(not self.window.recording)
        self.update_analog_calibration_status()

    def update_dynamic_ui(self) -> None:
        mode=self.mode_combo.currentData(); vacuum=mode==ChannelMode.VACUUM_GAUGE; custom=mode==ChannelMode.CUSTOM_ANALOG; rs485=mode==ChannelMode.RS485_DEVICE
        self._set_rows_visible(self.vacuum_rows,vacuum); self._set_rows_visible(self.custom_rows,custom); self._set_rows_visible(self.rs485_rows,rs485)
        analog_path = custom or (vacuum and self.source_combo.currentData() == "analog")
        self.analog_cal_section.setVisible(analog_path)
        self.view_label.setVisible(not rs485); self.view_combo.setVisible(not rs485); self.pump_graph_box.setVisible(rs485)
        self.show_detection_box.setVisible(vacuum or custom); self.show_source_box.setVisible(vacuum or custom); self.show_gas_box.setVisible(vacuum)
        self.show_sensor_voltage_box.setVisible(custom or (vacuum and self.source_combo.currentData()=="analog")); self.show_uncorrected_box.setVisible(vacuum); self.show_rs485_status_box.setVisible(rs485); self.show_rs485_address_box.setVisible(rs485); self.show_rs485_secondary_box.setVisible(rs485); self.show_rs485_controls_box.setVisible(rs485)
        graph_active=self.pump_graph_box.isChecked() if rs485 else self.view_combo.currentData()=="graph"; self.graph_section.setVisible(graph_active)
        if graph_active: self.graph_section.set_expanded(True)
        self.graph_y_scale_label.setVisible(vacuum)
        self.graph_y_scale_combo.setVisible(vacuum)
        analog_visible = self.mode_combo.currentData() == ChannelMode.CUSTOM_ANALOG or (
            self.mode_combo.currentData() == ChannelMode.VACUUM_GAUGE
            and self.source_combo.currentData() == "analog")
        self.analog_filter_label.setVisible(analog_visible)
        self.analog_filter_combo.setVisible(analog_visible)
        self._set_rows_visible(self.alarm_detail_rows,self.alarm_enabled.isChecked())
        if self.alarm_detail_rows[0][0] is not None: self.alarm_detail_rows[0][0].setVisible(self.alarm_enabled.isChecked() and rs485)
        self.alarm_variable_combo.setVisible(self.alarm_enabled.isChecked() and rs485); self.pump_error_alarm_box.setVisible(self.alarm_enabled.isChecked() and rs485)
        edwards = self.protocol_combo.currentData() == EDWARDS_PROTOCOL
        self.edwards_control_button.setVisible(rs485 and edwards)
        self.pfeiffer_advanced_button.setVisible(rs485 and not edwards)
        self.address_mode_combo.setItemText(0, "Automatic scan (0, then 1–98)" if edwards else "Automatic scan (001–255)")
        self.manual_address_edit.setToolTip("0: single-pump format; 1–98: assigned multi-drop node" if edwards else "1–255")
        self.rs485_protocol_label.setText(
            "Edwards ASCII protocol, 9600 baud. Address 0 selects the unaddressed single-pump format. "
            "Hardware note: the current nXDS pump manual A73501880_L says REMOTE pin 14 must be tied to 0 V for serial control, while the serial-comms manual A73501860 describes pin 14 as parallel-only. Verify the wiring against the manual for the exact pump revision. "
            "The normal dashboard is limited to live operating values and standby-speed control. Service counters, configuration, service reset, factory reset and node-address changes remain in Advanced."
            if edwards else
            "Pfeiffer Vacuum RS485 monitoring and operational control. The normal dashboard is limited to key live values plus rotation-speed and standby-speed setpoints. Heating, venting, gas mode, run-up configuration, switchpoints and service/status values are in Advanced."
        )
        self.serial_group.hide(); self.rs485_protocol_label.setVisible(rs485)
        self.advanced_section.setVisible(rs485 or (vacuum and self.source_combo.currentData()=="rs232"))
        if vacuum:
            self.lower_label.setText("Lower limit (mbar):"); self.upper_label.setText("Upper limit (mbar):"); self.update_serial_group()
        elif custom:
            unit=self.custom_unit_edit.text() or "unit"; self.lower_label.setText(f"Lower limit ({unit}):"); self.upper_label.setText(f"Upper limit ({unit}):")
        else:
            self.update_pump_alarm_labels()
        if self._alarm_ui_mode != mode:
            if vacuum:
                self.lower_edit.setText(f"{self.channel.lower_alarm_mbar:.6e}"); self.upper_edit.setText(f"{self.channel.upper_alarm_mbar:.6e}")
            elif custom:
                self.lower_edit.setText(f"{self.channel.custom_alarm_lower:g}"); self.upper_edit.setText(f"{self.channel.custom_alarm_upper:g}")
            else:
                self.lower_edit.setText(f"{self.channel.pump_alarm_lower:g}"); self.upper_edit.setText(f"{self.channel.pump_alarm_upper:g}")
            self._alarm_ui_mode = mode

    def update_mode_ui(self) -> None: self.update_dynamic_ui()

    def populate_options(self, sensor_name: str) -> None:
        if sensor_name not in self.profiles: return
        sensor=self.profiles[sensor_name]; cu=self.unit_combo.currentText(); cg=self.gas_combo.currentText(); self.unit_combo.clear(); self.unit_combo.addItems(sensor.units); self.gas_combo.clear(); self.gas_combo.addItems(sensor.gases)
        if cu in sensor.units: self.unit_combo.setCurrentText(cu)
        if cg in sensor.gases: self.gas_combo.setCurrentText(cg)
        self.update_ident_label(sensor_name); self.update_serial_group()

    def update_ident_label(self, sensor_name: str) -> None:
        if sensor_name not in self.profiles: return
        ident=self.profiles[sensor_name].data.get("identification",{}); value=ident.get("resistance_ohm")
        self.ident_label.setText("not specified" if value is None else f"{float(value)/1000:g} kΩ on gauge pin {ident.get('pin','?')}")

    def update_auto_detect_ui(self) -> None:
        enabled=self.auto_detect_box.isChecked()
        if enabled and self.channel.detected_profile_name in self.profiles:
            detected=self.channel.detected_profile_name; self.sensor_combo.blockSignals(True); self.sensor_combo.setCurrentText(detected); self.sensor_combo.blockSignals(False); self.populate_options(detected)
        self.detected_gauge_label.setText(self.channel.detection_label if enabled else "Manual selection"); self.sensor_combo.setEnabled(not enabled); self.update_serial_group()

    def current_effective_sensor(self) -> SensorProfile:
        if self.auto_detect_box.isChecked() and self.channel.detected_profile_name in self.profiles: return self.profiles[self.channel.detected_profile_name]
        return self.profiles[self.sensor_combo.currentText()]

    def update_serial_group(self) -> None:
        if self.mode_combo.currentData()!=ChannelMode.VACUUM_GAUGE: self.serial_group.hide(); return
        sensor=self.current_effective_sensor(); supported=sensor.supports_rs232
        if not supported:
            if self.source_combo.currentData()!="analog": self.source_combo.setCurrentIndex(self.source_combo.findData("analog"))
            self.source_combo.setEnabled(False); self.serial_group.hide(); return
        self.source_combo.setEnabled(True); selected=self.source_combo.currentData()=="rs232"; self.serial_group.setVisible(selected)
        if not selected: return
        info=self.channel.serial_info; lines=[f"Gauge: {sensor.name}",f"Protocol: {sensor.serial_protocol or 'RS232'}"]
        if info: lines += [f"Connection: {'Connected' if info.get('connected') else 'No data'}",f"Emission: {info.get('emission','n/a')}",f"Firmware: {info.get('firmware','n/a')}",f"Active filament: {info.get('active_filament','n/a')}",f"Errors: {', '.join(info.get('errors', [])) or 'None'}"]
        lines.append(f"Degas confirmation: {self.channel.degas_monitor.status_text(time.monotonic())}")
        self.serial_status_label.setText("\n".join(lines)); bag=sensor.name=="BAG552"; bpg=sensor.name in ("BPG402-S", "BPG400"); self.serial_buttons["degas_on"].setEnabled(bag or bpg); self.serial_buttons["degas_off"].setEnabled(bag or bpg)
        for action in ("emission_on","emission_off","filament_auto","filament_manual","filament_1","filament_2","read_filament_status"): self.serial_buttons[action].setVisible(bag); self.serial_buttons[action].setEnabled(bag)

    def send_serial_command(self, action: str) -> None:
        if action in ("degas_on","degas_off"):
            sensor=self.current_effective_sensor(); title="Start Degas?" if action=="degas_on" else "Stop Degas?"; body=f"Send {title[:-1]} to {sensor.name}?"
            if action=="degas_on": body += "\n\nThe implemented BPG402-S/BPG400/BAG552 profiles specify a maximum Degas duration of 3 minutes."
            if QMessageBox.question(self,title,body,QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.Cancel,QMessageBox.StandardButton.Cancel)!=QMessageBox.StandardButton.Yes: return
        ok,message=self.window.serial_command(self.channel.index,action)
        if not ok: QMessageBox.warning(self,"RS232 command",message)
        self.update_serial_group()

    def show_sensor_details(self) -> None: SensorDetailsDialog(self.profiles[self.sensor_combo.currentText()],self).exec()

    def refresh_custom_profile_combo(self, selected_key: str | None = None) -> None:
        current=selected_key if selected_key is not None else self.custom_profile_combo.currentData(); self.custom_profile_combo.blockSignals(True); self.custom_profile_combo.clear(); self.custom_profile_combo.addItem("Current / unsaved values",None)
        for key,profile in sorted(self.window.custom_sensor_profiles.items(),key=lambda item:str(item[1].get("name",item[0])).lower()): self.custom_profile_combo.addItem(str(profile.get("name",key)),key)
        if current is not None:
            i=self.custom_profile_combo.findData(current)
            if i>=0:self.custom_profile_combo.setCurrentIndex(i)
        self.custom_profile_combo.blockSignals(False)

    def custom_profile_payload(self, name: str) -> dict[str,Any]:
        return {"version":1,"name":name,"value_name":self.custom_name_edit.text().strip(),"unit":self.custom_unit_edit.text().strip(),"mapping_mode":self.mapping_combo.currentData(),"v1":float(self.v1_edit.text()),"y1":float(self.y1_edit.text()),"v2":float(self.v2_edit.text()),"y2":float(self.y2_edit.text()),"table":self.table_edit.toPlainText(),"formula":self.formula_edit.text().strip()}

    def load_custom_profile(self) -> None:
        key=self.custom_profile_combo.currentData()
        if key is None:return
        profile=self.window.custom_sensor_profiles.get(str(key))
        if not profile:return
        self.custom_name_edit.setText(str(profile.get("value_name","Custom value"))); self.custom_unit_edit.setText(str(profile.get("unit","unit"))); mapping=str(profile.get("mapping_mode","linear")); i=self.mapping_combo.findData(mapping)
        if i>=0:self.mapping_combo.setCurrentIndex(i)
        self.v1_edit.setText(f"{float(profile.get('v1',0)):g}"); self.y1_edit.setText(f"{float(profile.get('y1',0)):g}"); self.v2_edit.setText(f"{float(profile.get('v2',10)):g}"); self.y2_edit.setText(f"{float(profile.get('y2',100)):g}"); self.table_edit.setPlainText(str(profile.get("table","0, 0\n10, 100"))); self.formula_edit.setText(str(profile.get("formula","V"))); self.update_mapping_ui(); self.update_dynamic_ui()

    def validate_custom_sensor_mapping(self) -> tuple[bool,str]:
        if not self.custom_name_edit.text().strip(): return False,"Custom sensor value name must not be empty."
        if not self.custom_unit_edit.text().strip(): return False,"Custom sensor unit must not be empty."
        mode=self.mapping_combo.currentData()
        try:
            if mode=="linear":
                v1,y1,v2,y2=map(float,(self.v1_edit.text(),self.y1_edit.text(),self.v2_edit.text(),self.y2_edit.text()))
                if not(0<=v1<=10 and 0<=v2<=10):return False,"Custom calibration voltages must be between 0 and 10 V."
                if v1==v2:return False,"Custom calibration voltages must differ."
            elif mode=="table":
                points=parse_custom_table(self.table_edit.toPlainText())
                if any(v<0 or v>10 for v,_ in points):return False,"All calibration-table voltages must be between 0 and 10 V."
            else:
                formula=SafeFormula(self.formula_edit.text()); values=[formula.evaluate({"V":v}) for v in (0,5,10)]
                if not all(math.isfinite(v) for v in values):return False,"Custom formula produced a non-finite value."
        except Exception as exc:return False,f"Custom sensor mapping: {exc}"
        return True,""

    def update_mapping_ui(self) -> None:
        mode=self.mapping_combo.currentData(); linear=mode=="linear"; table=mode=="table"; formula=mode=="formula"
        for w in (self.v1_edit,self.y1_edit,self.v2_edit,self.y2_edit):w.setEnabled(linear)
        self.table_edit.setEnabled(table); self.formula_edit.setEnabled(formula); self.formula_help.setEnabled(formula)

    def update_address_ui(self) -> None:self.manual_address_edit.setEnabled(self.address_mode_combo.currentData()=="manual")

    def on_rs485_protocol_changed(self):
        self.populate_pump_choices()
        if self.protocol_combo.currentData() == EDWARDS_PROTOCOL:
            self.manual_address_edit.setText("0")
        elif self.manual_address_edit.text() == "0":
            self.manual_address_edit.setText("1")
        self.update_dynamic_ui()

    def rs485_preview_state(self):
        state = copy.copy(self.channel)
        state.rs485_protocol = self.protocol_combo.currentData()
        if state.rs485_protocol != self.channel.rs485_protocol:
            profile = self.window.rs485_fallback_profile(state)
            state.rs485_profile_key = profile.key if profile else ""
            state.rs485_device_name = ""
            if profile:
                state.pump_primary_param = profile.default_primary
                state.pump_secondary_params = list(profile.default_secondary)
                state.pump_alarm_parameter = profile.default_alarm_parameter
        return state

    def populate_pump_choices(self) -> None:
        preview = self.rs485_preview_state()
        profile = self.window.rs485_profile(preview)
        self.window.normalize_rs485_dashboard_selection(preview, profile)
        primary = preview.pump_primary_param
        alarm = preview.pump_alarm_parameter
        secondary = list(preview.pump_secondary_params)
        choices = self.window.rs485_parameter_choices(
            preview, include_text=False, scope="dashboard"
        )
        card_choices = self.window.rs485_parameter_choices(
            preview, include_text=True, scope="dashboard"
        )
        alarm_choices = self.window.rs485_parameter_choices(
            preview, include_text=False, scope="alarm"
        )
        self.primary_combo.clear()
        self.alarm_variable_combo.clear()
        for label, param in choices:
            self.primary_combo.addItem(label, param)
        for label, param in alarm_choices:
            self.alarm_variable_combo.addItem(label, param)
        primary_index = self.primary_combo.findData(primary)
        if primary_index >= 0:
            self.primary_combo.setCurrentIndex(primary_index)
        elif self.primary_combo.count():
            self.primary_combo.setCurrentIndex(0)
        alarm_index = self.alarm_variable_combo.findData(alarm)
        if alarm_index >= 0:
            self.alarm_variable_combo.setCurrentIndex(alarm_index)
        for combo, selected in zip(self.secondary_combos, secondary):
            combo.clear()
            combo.addItem("None", None)
            for label, param in card_choices:
                combo.addItem(label, param)
            selected_index = combo.findData(selected)
            if selected_index >= 0:
                combo.setCurrentIndex(selected_index)

    def update_pump_alarm_labels(self) -> None:
        param=self.alarm_variable_combo.currentData()
        if param is None:return
        meta=self.window.rs485_parameter_meta(self.channel,int(param)); unit=str(meta.get("unit","")); suffix=f" ({unit})" if unit else ""; self.lower_label.setText(f"Lower limit{suffix}:"); self.upper_label.setText(f"Upper limit{suffix}:")

    def scan_from_settings(self) -> None:
        if self.protocol_combo.currentData() != self.channel.rs485_protocol:
            QMessageBox.information(self, "Apply settings", "Apply the new protocol before scanning.")
            return
        if self.channel.channel_mode!=ChannelMode.RS485_DEVICE:QMessageBox.information(self,"RS485","Apply the RS485 device channel mode first. The automatic address scan starts after Apply.");return
        mode=self.address_mode_combo.currentData(); manual=None
        if mode=="manual":
            try:manual=int(self.manual_address_edit.text())
            except ValueError:QMessageBox.warning(self,"RS485","Address must be an integer: Edwards 0–98; Pfeiffer 1–255.");return
            if not ((0<=manual<=98) if self.protocol_combo.currentData()==EDWARDS_PROTOCOL else (1<=manual<=255)):QMessageBox.warning(self,"RS485","Address range: Edwards 0–98; Pfeiffer 1–255.");return
        self.window.request_rs485_scan(self.channel.index,force=True,address_mode=mode,manual_address=manual)

    def refresh_runtime_labels(self) -> None:
        self.update_analog_calibration_status()
        c=self.channel
        if c.rs485_profile_key!=self._last_pump_profile:self._last_pump_profile=c.rs485_profile_key;self.populate_pump_choices()
        address=f"{c.rs485_address:03d}" if c.rs485_address is not None else "not found"; self.pump_status_label.setText(f"{c.rs485_device_name or 'No device detected'} · address {address}\n{c.rs485_scan_status}")
        profile=self.window.rs485_profiles.get(c.rs485_profile_key); self.rs485_profile_label.setText(f"{profile.name} · automatically selected" if profile else "No matching device profile")
        self.detected_gauge_label.setText(c.detection_label if c.auto_detect else "Manual selection")
        if self.mode_combo.currentData()==ChannelMode.VACUUM_GAUGE:self.update_serial_group()

    def validate(self) -> tuple[bool,str]:
        try:lower=float(self.lower_edit.text());upper=float(self.upper_edit.text())
        except ValueError:return False,"Alarm limits must be valid numbers."
        if self.alarm_enabled.isChecked() and self.lower_enabled.isChecked() and self.upper_enabled.isChecked() and lower>=upper:return False,"Lower alarm limit must be smaller than upper alarm limit."
        try:
            delay = float(self.alarm_delay_edit.text())
            hysteresis = float(self.alarm_hysteresis_edit.text())
        except ValueError:
            return False, "Alarm delay and hysteresis must be numbers."
        if not all(math.isfinite(x) for x in (lower, upper, delay, hysteresis)):
            return False, "Alarm settings must be finite."
        if not 0 <= delay <= 60 or not 0 <= hysteresis <= 50:
            return False, "Alarm delay: 0–60 s; hysteresis: 0–50 %."
        mode=self.mode_combo.currentData()
        analog_path = mode == ChannelMode.CUSTOM_ANALOG or (
            mode == ChannelMode.VACUUM_GAUGE and self.source_combo.currentData() == "analog"
        )
        if self.analog_cal_enable.isChecked():
            try:
                m1, r1, m2, r2 = self.analog_calibration_values()
            except ValueError:
                return False, "Analog calibration points must be valid numbers."
            try:
                validate_analog_calibration(m1, r1, m2, r2)
            except ValueError as exc:
                return False, str(exc)
        if self._capture_timer.isActive():
            return False, "Wait for the calibration capture to finish."
        if mode==ChannelMode.CUSTOM_ANALOG:
            ok,msg=self.validate_custom_sensor_mapping()
            if not ok:return ok,msg
        if mode==ChannelMode.RS485_DEVICE and self.address_mode_combo.currentData()=="manual":
            try:address=int(self.manual_address_edit.text())
            except ValueError:return False,"Address must be an integer: Edwards 0–98; Pfeiffer 1–255."
            if not ((0<=address<=98) if self.protocol_combo.currentData()==EDWARDS_PROTOCOL else (1<=address<=255)):return False,"Address range: Edwards 0–98; Pfeiffer 1–255."
        return True,""

    def apply_to_channel(self) -> None:
        self.channel.alarm_on_measurement_error = self.measurement_error_alarm_box.isChecked()
        self.channel.alarm_delay_seconds = float(self.alarm_delay_edit.text())
        self.channel.alarm_hysteresis_percent = float(self.alarm_hysteresis_edit.text())
        c=self.channel
        new_filter_seconds = float(self.analog_filter_combo.currentData())
        if c.analog_filter_seconds != new_filter_seconds:
            c.analog_voltage_filter.reset()
        c.analog_filter_seconds = new_filter_seconds
        c.rs485_protocol=self.protocol_combo.currentData(); mode=self.mode_combo.currentData(); c.channel_mode=mode; c.view_mode=self.view_combo.currentData(); c.graph_time_mode=self.graph_time_combo.currentData(); c.graph_y_scale=self.graph_y_scale_combo.currentData() if mode==ChannelMode.VACUUM_GAUGE else "linear"; c.auto_scale=self.auto_scale_box.isChecked(); c.curve_color=self.color_combo.currentData(); c.alarm_enabled=self.alarm_enabled.isChecked(); c.lower_alarm_enabled=self.lower_enabled.isChecked(); c.upper_alarm_enabled=self.upper_enabled.isChecked(); c.alarm_sound_enabled=self.sound_enabled.isChecked()
        c.show_detection=self.show_detection_box.isChecked(); c.show_measurement_source=self.show_source_box.isChecked(); c.show_gas=self.show_gas_box.isChecked(); c.show_calibration=c.show_gas; c.show_sensor_voltage=self.show_sensor_voltage_box.isChecked(); c.show_uncorrected_pressure=self.show_uncorrected_box.isChecked(); c.show_rs485_status=self.show_rs485_status_box.isChecked(); c.show_rs485_address=self.show_rs485_address_box.isChecked(); c.show_rs485_secondary=self.show_rs485_secondary_box.isChecked(); c.show_rs485_controls=self.show_rs485_controls_box.isChecked()
        if not self.window.recording:
            enabled = self.analog_cal_enable.isChecked()
            values = self.analog_calibration_values() if enabled else (
                c.analog_cal_measured_v1, c.analog_cal_reference_v1,
                c.analog_cal_measured_v2, c.analog_cal_reference_v2,
            )
            # A reset is represented by disabled identity points. Invalid
            # disabled edits never replace the previous numeric calibration.
            if not enabled:
                try:
                    edited = self.analog_calibration_values()
                    if edited == (0.0, 0.0, 10.0, 10.0):
                        values = edited
                except ValueError:
                    pass
            previous = (c.analog_cal_measured_v1, c.analog_cal_reference_v1,
                        c.analog_cal_measured_v2, c.analog_cal_reference_v2)
            if values != previous or enabled != c.analog_calibration_enabled:
                c.analog_calibrated_at = datetime.now().astimezone().isoformat(timespec="seconds") if enabled else ""
            c.analog_calibration_enabled = enabled
            c.analog_cal_measured_v1, c.analog_cal_reference_v1, c.analog_cal_measured_v2, c.analog_cal_reference_v2 = values
        if mode==ChannelMode.VACUUM_GAUGE:
            c.auto_detect=self.auto_detect_box.isChecked(); c.sensor=self.profiles[c.detected_profile_name] if c.auto_detect and c.detected_profile_name in self.profiles else self.profiles[self.sensor_combo.currentText()]; c.measurement_source=self.source_combo.currentData(); c.unit=self.unit_combo.currentText() if self.unit_combo.currentText() in c.sensor.units else c.sensor.units[0]; c.gas=self.gas_combo.currentText() if self.gas_combo.currentText() in c.sensor.gases else c.sensor.gases[0]; c.lower_alarm_mbar=float(self.lower_edit.text()); c.upper_alarm_mbar=float(self.upper_edit.text())
        elif mode==ChannelMode.CUSTOM_ANALOG:
            c.measurement_source="analog"; c.auto_detect=False; c.custom_name=self.custom_name_edit.text().strip(); c.custom_unit=self.custom_unit_edit.text().strip(); c.custom_mapping_mode=self.mapping_combo.currentData()
            if c.custom_mapping_mode=="linear":c.custom_v1=float(self.v1_edit.text());c.custom_y1=float(self.y1_edit.text());c.custom_v2=float(self.v2_edit.text());c.custom_y2=float(self.y2_edit.text())
            elif c.custom_mapping_mode=="table":c.custom_table=self.table_edit.toPlainText()
            else:c.custom_formula=self.formula_edit.text().strip()
            c.custom_alarm_lower=float(self.lower_edit.text());c.custom_alarm_upper=float(self.upper_edit.text())
        else:
            c.measurement_source="rs485"; c.auto_detect=False; c.rs485_address_mode=self.address_mode_combo.currentData(); c.rs485_manual_address=int(self.manual_address_edit.text()) if c.rs485_address_mode=="manual" else c.rs485_manual_address; c.pump_primary_param=int(self.primary_combo.currentData()); c.pump_secondary_params=[combo.currentData() for combo in self.secondary_combos]; c.pump_show_graph=self.pump_graph_box.isChecked(); c.pump_alarm_parameter=int(self.alarm_variable_combo.currentData()); c.pump_alarm_lower=float(self.lower_edit.text()); c.pump_alarm_upper=float(self.upper_edit.text()); c.pump_alarm_on_error=self.pump_error_alarm_box.isChecked()



class CsvTableModel(QAbstractTableModel):
    def __init__(self, header: list[str], rows: list[list[str]], parent=None) -> None:
        super().__init__(parent)
        self.header = header
        self.rows = rows

    def rowCount(self, parent=QModelIndex()) -> int:
        return len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return len(self.header)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role != Qt.ItemDataRole.DisplayRole:
            return None
        row = self.rows[index.row()]
        return row[index.column()] if index.column() < len(row) else ""

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            return self.header[section] if section < len(self.header) else ""
        return str(section + 1)


class RecordingViewerDialog(QDialog):
    def __init__(self, recording_path: Path, parent=None) -> None:
        super().__init__(parent)
        self.recording_path = Path(recording_path)
        self.setWindowTitle(self.recording_path.name)
        self.resize(1100, 650)

        self.header, self.rows = load_semicolon_csv(self.recording_path)
        root = QVBoxLayout(self)
        tabs = QTabWidget()
        root.addWidget(tabs, 1)

        graph_page = QWidget()
        graph_layout = QVBoxLayout(graph_page)
        controls = QHBoxLayout()
        controls.addWidget(QLabel("Series:"))
        self.series_combo = QComboBox()
        self.numeric_indices = numeric_columns(self.header, self.rows)
        for index in self.numeric_indices:
            self.series_combo.addItem(self.header[index], index)
        self.log_box = QCheckBox("Logarithmic Y-axis")
        self.recording_log_badge = QLabel("LOG SCALE")
        self.recording_log_badge.setObjectName("graphScaleBadge")
        self.recording_log_badge.hide()
        controls.addWidget(self.series_combo, 1)
        controls.addWidget(self.log_box)
        graph_layout.addLayout(controls)
        graph_layout.addWidget(
            self.recording_log_badge,
            0,
            Qt.AlignmentFlag.AlignHCenter,
        )

        self.recording_elapsed_axis = ElapsedTimeAxisItem(orientation="bottom")
        self.recording_graph = pg.PlotWidget(
            axisItems={
                "left": ScientificAxisItem(orientation="left"),
                "bottom": self.recording_elapsed_axis,
            }
        )
        self.recording_graph.setBackground(None)
        self.recording_graph.showGrid(x=True, y=True, alpha=0.18)
        graph_layout.addWidget(self.recording_graph, 1)

        # Keep one PlotDataItem alive instead of constructing an item with
        # clipToView during QGraphicsScene insertion. Some recent pyqtgraph /
        # PySide combinations query the parent view too early in that path.
        self.recording_curve = self.recording_graph.plot(
            [],
            [],
            pen=pg.mkPen(width=2),
            connect="finite",
        )
        self.recording_curve.setClipToView(True)
        self.recording_curve.setDownsampling(
            auto=True,
            method="peak",
        )

        if self.series_combo.count() == 0:
            self.series_combo.addItem("No numeric series", None)
            self.series_combo.setEnabled(False)
            self.log_box.setEnabled(False)
        else:
            preferred = next(
                (
                    i for i in range(self.series_combo.count())
                    if "Pressure" in self.series_combo.itemText(i)
                ),
                0,
            )
            self.series_combo.setCurrentIndex(preferred)

        self.series_combo.currentIndexChanged.connect(self.refresh_graph)
        self.log_box.toggled.connect(self.refresh_graph)
        tabs.addTab(graph_page, "Graph")

        table_page = QWidget()
        table_layout = QVBoxLayout(table_page)
        table = QTableView()
        summary_header, summary_rows = recording_pressure_table(
            self.header,
            self.rows,
        )
        self.table_model = CsvTableModel(
            summary_header,
            summary_rows,
            table,
        )
        table.setModel(self.table_model)
        table.setAlternatingRowColors(True)
        table.setSortingEnabled(False)
        table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        table.verticalHeader().setVisible(False)
        table_layout.addWidget(table, 1)

        table_note = QLabel(
            "This compact table shows time plus the device, pressure and unit "
            "for Channel 1 and Channel 2 side by side. Open the CSV file "
            "externally to view all recorded diagnostic and event information."
        )
        table_note.setWordWrap(True)
        table_note.setObjectName("recordingTableHint")
        table_layout.addWidget(table_note)
        tabs.addTab(table_page, "Table")

        info = QLabel(
            f"{len(self.rows):,} stored CSV rows · "
            f"{len(summary_rows):,} measurement times in compact table"
        )
        root.addWidget(info)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.refresh_graph()

    def refresh_graph(self) -> None:
        column = self.series_combo.currentData()
        if column is None:
            self.recording_curve.setData([], [])
            return

        elapsed_index = None
        for candidate in ("Elapsed Time [s]", "elapsed_s"):
            if candidate in self.header:
                elapsed_index = self.header.index(candidate)
                break

        x_values: list[float] = []
        y_values: list[float] = []
        log_mode = self.log_box.isChecked()

        for row_index, row in enumerate(self.rows):
            if column >= len(row):
                continue
            value_text = row[column].strip()
            if not value_text:
                continue
            try:
                y = float(value_text)
            except ValueError:
                continue
            if not math.isfinite(y) or (log_mode and y <= 0):
                continue

            if elapsed_index is not None and elapsed_index < len(row):
                try:
                    x = float(row[elapsed_index])
                except ValueError:
                    x = float(row_index)
            else:
                x = float(row_index)
            x_values.append(x)
            y_values.append(y)

        self.recording_graph.getPlotItem().setLogMode(x=False, y=log_mode)
        self.recording_log_badge.setVisible(log_mode)
        self.recording_graph.showGrid(
            x=True,
            y=True,
            alpha=0.18,
        )
        max_elapsed = max(x_values) if x_values else 0.0
        self.recording_elapsed_axis.set_elapsed_seconds(max_elapsed)
        self.recording_graph.setLabel(
            "bottom",
            "Elapsed time",
            units=self.recording_elapsed_axis.display_unit,
        )
        left_label = self.series_combo.currentText()
        if log_mode:
            left_label += " · logarithmic"
        self.recording_graph.setLabel("left", left_label)
        self.recording_curve.setData(
            x_values,
            y_values,
            connect="finite",
        )


class RecordingsDialog(QDialog):
    def __init__(self, window: "GaugeController", parent: QWidget | None = None) -> None:
        super().__init__(parent if parent is not None else window)
        self.window = window
        self.setWindowTitle("Recordings")
        self.resize(900, 500)
        root = QVBoxLayout(self)

        self.table = QTableWidget(0, 4)
        self.table.setObjectName("recordingsTable")
        self.table.setAlternatingRowColors(True)
        self.table.setHorizontalHeaderLabels(["Recording", "Modified", "Size", "File"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setColumnHidden(3, True)
        self.table.doubleClicked.connect(self.open_selected)
        root.addWidget(self.table, 1)

        actions = QHBoxLayout()
        for label, callback in (
            ("Open", self.open_selected),
            ("Export to USB", self.export_selected),
            ("Rename", self.rename_selected),
            ("Delete", self.delete_selected),
            ("Refresh", self.refresh),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            actions.addWidget(button)
        actions.addStretch()
        root.addLayout(actions)

        note = QLabel(
            "Recordings are stored internally on the Gauge Controller. "
            "Insert a USB stick and use Export to USB to copy a selected CSV."
        )
        note.setWordWrap(True)
        root.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.refresh()

    def refresh(self) -> None:
        RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
        files = sorted(
            RECORDINGS_DIR.glob("*.csv"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        self.table.setRowCount(len(files))
        for row, path in enumerate(files):
            stat = path.stat()
            display_name = re.sub(
                r"^\d{4}-\d{2}-\d{2}_\d{6}_",
                "",
                path.stem,
            ).replace("_", " ")
            modified = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
            values = (display_name, modified, human_size(stat.st_size), str(path))
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
        if files:
            self.table.selectRow(0)
            self.table.setCurrentCell(0, 0)

    def selected_path(self) -> Path | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 3)
        return Path(item.text()) if item else None

    def _is_active_recording(self, path: Path) -> bool:
        if not self.window.recording or self.window.csv_file is None:
            return False
        try:
            return Path(self.window.csv_file.name).resolve() == path.resolve()
        except Exception:
            return False

    def open_selected(self, *_args) -> None:
        path = self.selected_path()
        if path is None or not path.exists():
            return
        RecordingViewerDialog(path, self).exec()

    def export_selected(self) -> None:
        path = self.selected_path()
        if path is None:
            return
        if self._is_active_recording(path):
            QMessageBox.information(
                self,
                "Export to USB",
                "Stop the active recording before exporting it.",
            )
            return
        mounts = find_external_mounts()
        if not mounts:
            QMessageBox.information(
                self,
                "Export to USB",
                "No writable external USB drive was detected. Insert a USB stick and try again.",
            )
            return

        labels = [str(mount) for mount in mounts]
        choice, ok = QInputDialog.getItem(
            self,
            "Export to USB",
            "Destination:",
            labels,
            0,
            False,
        )
        if not ok:
            return
        destination = mounts[labels.index(choice)]
        try:
            exported = export_recording(path, destination)
        except Exception as exc:
            QMessageBox.critical(self, "Export to USB", str(exc))
            return
        QMessageBox.information(
            self,
            "Export complete",
            f"Copied to:\n{exported}",
        )

    def rename_selected(self) -> None:
        path = self.selected_path()
        if path is None:
            return
        if self._is_active_recording(path):
            QMessageBox.information(
                self,
                "Rename recording",
                "Stop the active recording before renaming it.",
            )
            return
        current = re.sub(
            r"^\d{4}-\d{2}-\d{2}_\d{6}_",
            "",
            path.stem,
        ).replace("_", " ")
        name, ok = TouchKeyboardDialog.get_text(
            self,
            title="Rename recording",
            prompt="New name:",
            value=current,
        )
        if not ok or not name.strip():
            return
        clean = sanitize_recording_name(name)
        match = re.match(r"^(\d{4}-\d{2}-\d{2}_\d{6}_)", path.stem)
        prefix = match.group(1) if match else ""
        destination = path.with_name(prefix + clean + ".csv")
        if destination.exists():
            QMessageBox.warning(self, "Rename recording", "A recording with that filename already exists.")
            return
        try:
            metadata = path.with_suffix(".metadata.json")
            target_metadata = destination.with_suffix(".metadata.json")
            if target_metadata.exists():
                raise OSError("Metadata with that filename already exists.")
            path.rename(destination)
            try:
                if metadata.exists():
                    metadata.rename(target_metadata)
            except OSError:
                destination.rename(path)
                raise
        except OSError as exc:
            QMessageBox.critical(self, "Rename recording", str(exc))
            return
        self.refresh()

    def delete_selected(self) -> None:
        path = self.selected_path()
        if path is None:
            return
        if self._is_active_recording(path):
            QMessageBox.warning(
                self,
                "Delete recording",
                "Stop the active recording before deleting it.",
            )
            return
        answer = QMessageBox.question(
            self,
            "Delete recording?",
            f"Delete {path.name}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            path.unlink()
            path.with_suffix(".metadata.json").unlink(missing_ok=True)
        except OSError as exc:
            QMessageBox.critical(self, "Delete recording", str(exc))
            return
        self.refresh()



class ChannelStatusDialog(QDialog):
    def __init__(
        self,
        window: "GaugeController",
        channel_index: int,
    ) -> None:
        super().__init__(window)
        self.window = window
        self.channel_index = channel_index
        self.state = window.channels[channel_index]
        self.setWindowTitle(
            f"Channel {channel_index + 1} status"
        )
        self.resize(650, 390)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        header = QLabel(
            f"CHANNEL {channel_index + 1}"
        )
        header.setObjectName("statusDialogHeader")
        root.addWidget(header)

        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(10)
        root.addLayout(self.grid, 1)

        self.tiles: dict[str, tuple[QFrame, QLabel]] = {}
        tile_specs = (
            ("value", "CURRENT VALUE", 0, 0, 1, 2),
            ("device", "DEVICE", 1, 0, 1, 1),
            ("status", "MEASUREMENT", 1, 1, 1, 1),
            ("connection", "CONNECTION", 2, 0, 1, 1),
            ("source", "SOURCE", 2, 1, 1, 1),
        )
        for key, title, row, column, row_span, column_span in tile_specs:
            frame = QFrame()
            frame.setObjectName("statusTile")
            layout = QVBoxLayout(frame)
            layout.setContentsMargins(12, 9, 12, 10)
            layout.setSpacing(3)

            caption = QLabel(title)
            caption.setObjectName("statusTileCaption")
            value = QLabel("—")
            value.setObjectName(
                "statusTilePrimaryValue"
                if key == "value"
                else "statusTileValue"
            )
            value.setWordWrap(True)
            layout.addWidget(caption)
            layout.addWidget(value)

            self.grid.addWidget(
                frame,
                row,
                column,
                row_span,
                column_span,
            )
            self.tiles[key] = (frame, value)

        actions = QHBoxLayout()
        show_channel = QPushButton(
            f"Show Channel {channel_index + 1}"
        )
        show_both = QPushButton("Show both channels")
        show_channel.clicked.connect(self.show_channel)
        show_both.clicked.connect(self.show_both)
        actions.addWidget(show_channel)
        actions.addWidget(show_both)
        actions.addStretch()
        root.addLayout(actions)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Close
        )
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self.refresh)
        self.refresh_timer.start(500)
        self.refresh()

    def _set_tile(
        self,
        key: str,
        value: str,
        *,
        visible: bool = True,
    ) -> None:
        frame, label = self.tiles[key]
        if label.text() != value:
            label.setText(value)
        frame.setVisible(visible)

    def refresh(self) -> None:
        s = self.state

        if s.status == MeasurementStatus.OK:
            if s.channel_mode == ChannelMode.VACUUM_GAUGE:
                current = f"{s.corrected:.3e} {s.unit}"
            elif s.channel_mode == ChannelMode.CUSTOM_ANALOG:
                current = f"{s.current_value:g} {s.custom_unit}"
            else:
                meta = self.window.rs485_parameter_meta(
                    s,
                    s.pump_primary_param,
                )
                current = self.window.format_rs485_value(
                    s.current_value,
                    meta,
                )
        else:
            current = "—"
        self._set_tile("value", current)

        if s.channel_mode == ChannelMode.VACUUM_GAUGE:
            device = s.sensor.name
            source = (
                "RS232"
                if s.measurement_source == "rs232"
                else "Analog"
            )

        elif s.channel_mode == ChannelMode.CUSTOM_ANALOG:
            device = s.custom_name
            source = "Analog"

        else:
            device = s.rs485_device_name or "RS485 device"
            source = (
                f"RS485 address {s.rs485_address:03d}"
                if s.rs485_address is not None
                else "RS485"
            )

        self._set_tile("device", device)
        self._set_tile("status", s.status)
        self._set_tile("connection", s.connection_status)
        self._set_tile("source", source)

    def show_channel(self) -> None:
        self.window.display_mode = (
            f"channel_{self.channel_index + 1}"
        )
        self.window.apply_all_settings()
        self.window.save_settings()
        self.accept()

    def show_both(self) -> None:
        self.window.display_mode = "both"
        self.window.apply_all_settings()
        self.window.save_settings()
        self.accept()


class SettingsDialog(QDialog):

    def __init__(self, window: "PressureMonitor") -> None:
        super().__init__(window)
        self.window = window
        errors = window.reload_sensor_profiles()
        self.setWindowTitle("Measurement settings")
        self.resize(1180, 650)
        self.setMinimumSize(800, 500)

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        self.tabs = QTabWidget()
        self.tabs.setObjectName("settingsTabs")

        general = QWidget()
        gl = QVBoxLayout(general)

        global_group = QGroupBox("Global display")
        gf = QFormLayout(global_group)
        self.display_combo = QComboBox()
        self.display_combo.addItem("Show both channels", "both")
        self.display_combo.addItem("Show channel 1 only", "channel_1")
        self.display_combo.addItem("Show channel 2 only", "channel_2")
        self.display_combo.setCurrentIndex(max(0, self.display_combo.findData(window.display_mode)))
        self.theme_combo = QComboBox()
        for title, value in (("Neutral", "neutral"), ("Ocean", "ocean"), ("Forest", "forest"), ("Aubergine", "aubergine"), ("Warm", "warm")):
            self.theme_combo.addItem(title, value)
        self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(window.ui_theme)))
        self.dark_box = QCheckBox("Dark mode")
        self.dark_box.setChecked(window.dark_mode)
        gf.addRow("Visible channels:", self.display_combo)
        gf.addRow("UI color scheme:", self.theme_combo)
        gf.addRow("", self.dark_box)
        gl.addWidget(global_group)

        self.recording_group = QGroupBox("Recording")
        rf = QFormLayout(self.recording_group)
        self.recording_mode_combo = QComboBox()
        self.recording_mode_combo.addItem("Standard", "standard")
        self.recording_mode_combo.addItem("Full diagnostic", "diagnostic")
        self.recording_mode_combo.setCurrentIndex(max(0, self.recording_mode_combo.findData(window.recording_mode)))
        self.record_environment_box = QCheckBox("PCB temperature and fan state")
        self.record_environment_box.setChecked(window.record_include_environment)
        self.record_status_box = QCheckBox("Channel status")
        self.record_status_box.setChecked(window.record_include_status)
        self.record_voltage_box = QCheckBox("Sensor / input voltage")
        self.record_voltage_box.setChecked(window.record_include_sensor_voltage)
        self.record_gas_box = QCheckBox("Gas and gas correction factor")
        self.record_gas_box.setChecked(window.record_include_gas_calibration)
        self.record_secondary_box = QCheckBox("RS485 secondary values")
        self.record_secondary_box.setChecked(window.record_include_rs485_secondary)
        rf.addRow("Recording format:", self.recording_mode_combo)
        self.record_option_widgets = [
            self.record_environment_box,
            self.record_status_box,
            self.record_voltage_box,
            self.record_gas_box,
            self.record_secondary_box,
        ]
        for widget in self.record_option_widgets:
            rf.addRow("", widget)
        note = QLabel(
            "Recordings are saved automatically in the internal recordings folder. "
            "Use the Recordings menu to open or export them to a USB stick."
        )
        note.setWordWrap(True)
        rf.addRow("", note)
        self.recording_group.setEnabled(not window.recording)
        gl.addWidget(self.recording_group)

        system_group = QGroupBox("System")
        sg = QHBoxLayout(system_group)
        diagnostics = QPushButton("Hardware Diagnostics")
        diagnostics.clicked.connect(lambda: DiagnosticsDialog(window, self).exec())
        open_recordings = QPushButton("Open Recordings")
        open_recordings.clicked.connect(lambda: RecordingsDialog(window, self).exec())
        sg.addWidget(diagnostics)
        sg.addWidget(open_recordings)
        sg.addStretch()
        gl.addWidget(system_group)

        # Rarely changed global alarm-output settings live at the bottom of General.
        self.alarm_output_section = CollapsibleSection("Alarm outputs", expanded=False)
        sf = QFormLayout()
        self.alarm_output_section.body_layout.addLayout(sf)
        self.buzzer_box = QCheckBox("Internal passive buzzer (GPIO19)")
        self.buzzer_box.setChecked(window.alarm_buzzer_enabled)
        self.audio_box = QCheckBox("Raspberry Pi AUX / audio output")
        self.audio_box.setChecked(window.alarm_audio_enabled)
        self.audio_volume_edit = TouchNumberLineEdit(f"{window.alarm_audio_volume*100:.0f}", label="Audio volume")
        audio_note = QLabel("Audio uses the Raspberry Pi system-default output.")
        audio_note.setWordWrap(True)
        test_row = QWidget()
        tl = QHBoxLayout(test_row)
        tl.setContentsMargins(0, 0, 0, 0)
        for label, kind in (("Test LOW", AlarmKind.LOW), ("Test HIGH", AlarmKind.HIGH), ("Test ERROR", AlarmKind.ERROR)):
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, k=kind: self.test_alarm(k))
            tl.addWidget(button)
        sf.addRow("", self.buzzer_box)
        sf.addRow("", self.audio_box)
        sf.addRow("Audio volume (%):", self.audio_volume_edit)
        sf.addRow("", audio_note)
        sf.addRow("", test_row)
        gl.addWidget(self.alarm_output_section)

        self.cooling_section = CollapsibleSection("Temperature / Cooling", expanded=False)
        cf = QFormLayout()
        self.cooling_section.body_layout.addLayout(cf)
        self.temperature_label = QLabel(window.temperature_text())
        self.fan_status_label = QLabel("ON" if window.fan_output.state else "OFF")
        self.fan_auto_box = QCheckBox("Automatic fan control")
        self.fan_auto_box.setChecked(window.fan_auto)
        self.fan_on_edit = TouchNumberLineEdit(f"{window.fan_on_c:.1f}", label="Fan ON temperature")
        self.fan_off_edit = TouchNumberLineEdit(f"{window.fan_off_c:.1f}", label="Fan OFF temperature")
        self.manual_fan_box = QCheckBox("Force fan on")
        self.manual_fan_box.setChecked(window.fan_manual_on)
        self.manual_fan_box.setEnabled(not window.fan_auto)
        self.fan_auto_box.toggled.connect(lambda checked: self.manual_fan_box.setEnabled(not checked))
        cf.addRow("PCB temperature:", self.temperature_label)
        cf.addRow("Fan status:", self.fan_status_label)
        cf.addRow("", self.fan_auto_box)
        cf.addRow("Fan ON at:", self.fan_on_edit)
        cf.addRow("Fan OFF at:", self.fan_off_edit)
        cf.addRow("", self.manual_fan_box)
        gl.addWidget(self.cooling_section)

        # Rarely changed service setting. Keep it out of the normal workflow,
        # while preserving the hardware/simulation switch for diagnostics.
        self.advanced_system_section = CollapsibleSection("Advanced system settings", expanded=False)
        system_form = QFormLayout()
        self.advanced_system_section.body_layout.addLayout(system_form)
        self.input_mode_combo = QComboBox()
        self.input_mode_combo.addItem("Real hardware", "hardware")
        self.input_mode_combo.addItem("Simulation", "simulation")
        self.input_mode_combo.setCurrentIndex(max(0, self.input_mode_combo.findData(
            "hardware" if window.hardware_mode else "simulation")))
        system_form.addRow("Measurement mode:", self.input_mode_combo)
        gl.addWidget(self.advanced_system_section)
        gl.addStretch()

        self.recording_mode_combo.currentIndexChanged.connect(self.update_recording_options)
        self.update_recording_options()
        self.tabs.addTab(self._scroll_page(general), "General")

        self.channel_widgets = [
            ChannelSettingsWidget(window.channels[0], window.sensor_profiles, lambda: window.reset_channel_graph(0)),
            ChannelSettingsWidget(window.channels[1], window.sensor_profiles, lambda: window.reset_channel_graph(1)),
        ]
        if window.recording:
            self.recording_mode_combo.setEnabled(False)
            for option in self.record_option_widgets:
                option.setEnabled(False)
            for widget in self.channel_widgets:
                widget.measurement_section.setEnabled(False)
                widget.alarm_section.setEnabled(False)
                widget.analog_cal_section.setEnabled(False)
                widget.measurement_section.setToolTip(
                    "Measurement settings are locked while a recording is active."
                )
                widget.alarm_section.setToolTip(
                    "Alarm settings are locked while a recording is active."
                )
        self.tabs.addTab(self._scroll_page(self.channel_widgets[0]), "Channel 1")
        self.tabs.addTab(self._scroll_page(self.channel_widgets[1]), "Channel 2")

        root.addWidget(self.tabs, 1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Apply
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self._buttons = buttons
        self._applying = False
        self.apply_button = buttons.button(QDialogButtonBox.StandardButton.Apply)
        self.apply_button.clicked.connect(self.apply_settings)
        root.addWidget(buttons)

        self.temp_refresh_timer = QTimer(self)
        self.temp_refresh_timer.timeout.connect(self.refresh_runtime)
        self.temp_refresh_timer.start(750)
        if errors:
            QTimer.singleShot(
                0,
                lambda: QMessageBox.warning(
                    self,
                    "Some sensor profiles were ignored",
                    "\n".join(errors),
                ),
            )

    @staticmethod
    def _scroll_page(content: QWidget) -> QScrollArea:
        scroll=QScrollArea(); scroll.setWidgetResizable(True); scroll.setFrameShape(QScrollArea.Shape.NoFrame); scroll.setWidget(content); scroll.viewport().setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents,True); QScroller.grabGesture(scroll.viewport(),QScroller.ScrollerGestureType.LeftMouseButtonGesture); return scroll

    def update_recording_options(self) -> None:
        standard=self.recording_mode_combo.currentData()=="standard"
        for widget in self.record_option_widgets: widget.setVisible(standard)

    def _volume(self) -> float | None:
        try:value=float(self.audio_volume_edit.text())
        except ValueError:return None
        return value/100 if 0<=value<=100 else None

    def test_alarm(self, kind: str) -> None:
        volume=self._volume()
        if volume is None:QMessageBox.warning(self,"Alarm audio","Audio volume must be between 0 and 100 %.");return
        self.window.alarm_manager.test(kind,buzzer=self.buzzer_box.isChecked(),audio=self.audio_box.isChecked(),volume=volume)

    def refresh_runtime(self) -> None:
        self.temperature_label.setText(self.window.temperature_text()); self.fan_status_label.setText("ON" if self.window.fan_output.state else "OFF")
        for widget in self.channel_widgets:widget.refresh_runtime_labels()

    def apply_settings(self) -> bool:
        if self._applying and self.sender() is self.apply_button:
            return False
        try:fan_on=float(self.fan_on_edit.text());fan_off=float(self.fan_off_edit.text())
        except ValueError:QMessageBox.warning(self,"Cooling","Fan temperatures must be valid numbers.");return False
        if not math.isfinite(fan_on) or not math.isfinite(fan_off):
            QMessageBox.warning(self, "Cooling", "Fan temperatures must be finite.")
            return False
        if fan_off>=fan_on:QMessageBox.warning(self,"Cooling","Fan OFF temperature must be lower than Fan ON temperature.");return False
        volume=self._volume()
        if volume is None:QMessageBox.warning(self,"Alarm audio","Audio volume must be between 0 and 100 %.");return False
        for index,widget in enumerate(self.channel_widgets,1):
            valid,message=widget.validate()
            if not valid:QMessageBox.warning(self,f"Channel {index}",message);return False
        unusual = []
        if not self.window.recording:
            for index, widget in enumerate(self.channel_widgets, 1):
                if widget.analog_cal_enable.isChecked():
                    try:
                        gain, offset = validate_analog_calibration(*widget.analog_calibration_values())
                    except ValueError:
                        continue  # Hidden calibration is preserved; validated when used.
                    if abs(gain - 1) > 0.1 or abs(offset) > 0.1:
                        unusual.append(f"Channel {index}: gain {gain:.6g}, offset {offset:+.6g} V")
        if unusual and QMessageBox.warning(self, "Unusually large analog correction",
                "Verify the reference voltages and capture points before applying:\n" + "\n".join(unusual),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return False
        old_modes=[c.channel_mode for c in self.window.channels]
        old_graph_signatures=[c.graph_data_signature() for c in self.window.channels]
        old_config=[c.to_config() for c in self.window.channels]
        old_theme=(self.window.ui_theme, self.window.dark_mode)
        old_display=self.window.display_mode
        old_globals=(self.window.fan_auto, self.window.fan_on_c, self.window.fan_off_c,
                     self.window.fan_manual_on, self.window.alarm_buzzer_enabled,
                     self.window.alarm_audio_enabled, self.window.alarm_audio_volume,
                     self.window.requested_input_mode, self.window.recording_mode,
                     self.window.record_include_environment, self.window.record_include_status,
                     self.window.record_include_sensor_voltage, self.window.record_include_gas_calibration,
                     self.window.record_include_rs485_secondary)
        for widget in self.channel_widgets:widget.apply_to_channel()
        self.window.display_mode=self.display_combo.currentData(); self.window.ui_theme=self.theme_combo.currentData(); self.window.dark_mode=self.dark_box.isChecked(); selected=self.input_mode_combo.currentData(); current="hardware" if self.window.hardware_mode else "simulation"; self.window.requested_input_mode=selected; self.window.input_mode_restart_required=selected!=current
        self.window.fan_auto=self.fan_auto_box.isChecked(); self.window.fan_on_c=fan_on; self.window.fan_off_c=fan_off; self.window.fan_manual_on=self.manual_fan_box.isChecked(); self.window.alarm_buzzer_enabled=self.buzzer_box.isChecked(); self.window.alarm_audio_enabled=self.audio_box.isChecked(); self.window.alarm_audio_volume=volume; self.window.alarm_manager.configure(self.window.alarm_buzzer_enabled,self.window.alarm_audio_enabled,self.window.alarm_audio_volume)
        if not self.window.recording:
            self.window.recording_mode=self.recording_mode_combo.currentData(); self.window.record_include_environment=self.record_environment_box.isChecked(); self.window.record_include_status=self.record_status_box.isChecked(); self.window.record_include_sensor_voltage=self.record_voltage_box.isChecked(); self.window.record_include_gas_calibration=self.record_gas_box.isChecked(); self.window.record_include_rs485_secondary=self.record_secondary_box.isChecked()
        changed_indices={i for i, channel in enumerate(self.window.channels)
                         if channel.to_config() != old_config[i]}
        theme_changed=old_theme!=(self.window.ui_theme,self.window.dark_mode)
        display_changed=old_display!=self.window.display_mode
        new_globals=(self.window.fan_auto, self.window.fan_on_c, self.window.fan_off_c,
                     self.window.fan_manual_on, self.window.alarm_buzzer_enabled,
                     self.window.alarm_audio_enabled, self.window.alarm_audio_volume,
                     self.window.requested_input_mode, self.window.recording_mode,
                     self.window.record_include_environment, self.window.record_include_status,
                     self.window.record_include_sensor_voltage, self.window.record_include_gas_calibration,
                     self.window.record_include_rs485_secondary)
        changed=bool(changed_indices or theme_changed or display_changed or new_globals != old_globals)
        if changed:
            self.window.update_fan_control()
            self.window.configure_channel_interfaces(old_modes)
            for index,channel in enumerate(self.window.channels):
                if channel.graph_data_signature()!=old_graph_signatures[index]:
                    self.window.reset_channel_graph(index)
            # A channel visibility change does not modify channel settings,
            # but it MUST refresh both panels' dualView fonts and geometry.
            self.window.apply_all_settings(
                refresh_theme=theme_changed,
                refresh_panels=None if display_changed else changed_indices,
            )
            self.window.save_settings()  # Queued in a single background writer.
            self.window.update_status_bar()
        if self.window.input_mode_restart_required:QMessageBox.information(self,"Restart required","The measurement mode has been changed. Restart the Gauge Controller application to activate the new mode.")
        for widget in self.channel_widgets:widget.update_auto_detect_ui();widget.update_dynamic_ui();widget.refresh_runtime_labels()
        return True

    def reject(self) -> None:
        for widget in self.channel_widgets:
            widget._capture_timer.stop()
        super().reject()

    def accept(self) -> None:
        if self._applying:
            return
        self._applying = True
        self._buttons.setEnabled(False)
        try:
            if self.apply_settings():
                self.temp_refresh_timer.stop()
                super().accept()
        finally:
            self._applying = False
            if self.isVisible():
                self._buttons.setEnabled(True)


class PressureMonitor(QMainWindow):
    """Shared window behavior used by the current GaugeController."""

    def load_config(self) -> dict[str, Any]:
        data, source = load_config_with_backup(
            CONFIG_PATH,
            CONFIG_BACKUP_PATH,
        )

        if source == "backup":
            logger.warning(
                "Primary config.json could not be loaded; using config.backup.json."
            )
        elif source == "default" and CONFIG_PATH.exists():
            logger.error(
                "Neither config.json nor config.backup.json could be loaded; "
                "using defaults."
            )

        return data

    def reload_sensor_profiles(self) -> list[str]:
        USER_SENSOR_DIR.mkdir(exist_ok=True)
        loaded: dict[str, SensorProfile] = {}
        errors: list[str] = []

        for path in sorted(USER_SENSOR_DIR.glob("*.json")):
            if path.name.startswith("."):
                continue

            if path.name == "gauge_identification_reference.json":
                continue

            try:
                document = json.loads(
                    path.read_text(encoding="utf-8")
                )

                # Auxiliary JSON documents in the sensors directory are ignored
                # unless they actually declare a sensor profile.
                if not isinstance(document, dict):
                    continue
                if "name" not in document or "profile" not in document:
                    continue

                name, profile = validate_sensor_document(document)
                loaded[name] = SensorProfile(name, profile)

            except Exception as exc:
                message = f"{path.name}: {exc}"
                errors.append(message)
                logger.warning(
                    "Ignored sensor profile: %s",
                    message,
                )

        if not loaded:
            raise RuntimeError(
                "No valid sensor JSON files were found."
            )

        self.sensor_profiles = loaded

        if hasattr(self, "identifier"):
            self.identifier.profiles = loaded

        return errors

    def open_settings(self) -> None:
        SettingsDialog(self).exec()

    def apply_all_settings(self, *, refresh_theme: bool = True,
                           refresh_panels: set[int] | None = None) -> None:
        if refresh_theme:
            self.apply_theme()
            # Theme refresh already redraws the panel graphs.
            refresh_panels = set()
        for index in (range(len(self.panels)) if refresh_panels is None else refresh_panels):
            self.panels[index].refresh_configuration()

        self.panels[0].setVisible(self.display_mode in {"both", "channel_1"})
        self.panels[1].setVisible(self.display_mode in {"both", "channel_2"})
        self.channel_separator.setVisible(self.display_mode == "both")
        self.panels_layout.invalidate()
        for panel in self.panels:
            panel.big_pressure.request_fit()

    def reset_channel_graph(self, index: int) -> None:
        self.channels[index].reset_graph()
        self.panels[index].reset_graph_view()

    def serial_command(
        self, channel_index: int, action: str
    ) -> tuple[bool, str]:
        state = self.channels[channel_index]
        release = getattr(self, "_rs485_release_future", None)
        if state.channel_mode != ChannelMode.VACUUM_GAUGE:
            return False, "Channel is not in vacuum-gauge mode."
        if channel_index == 1 and release is not None and not release.done():
            return False, "The serial interface is still being released. Try again shortly."
        port = self.serial_ports[channel_index]
        ok, message = port.send(state.sensor.name, action)

        if ok:
            if action in ("degas_on", "degas_off"):
                state.degas_monitor.requested(
                    action == "degas_on", time.monotonic()
                )
                logger.info("CH%d %s sent; awaiting fresh RS232 Degas status", channel_index + 1, action)
            if 0 <= channel_index < len(self.panels):
                self.panels[channel_index].update_degas_badge()

        return ok, message

    def update_environment(self) -> None:
        self.current_temperature_c=self.temperature_sensor.read_celsius();self.update_fan_control()
        if hasattr(self,'status_temperature'):self.update_status_bar()

    def update_fan_control(self) -> None:
        if self.fan_auto:
            if self.current_temperature_c is None:
                # Keep cooling available if the temperature cannot be measured.
                self.fan_output.set(True)
                return
            if (
                not self.fan_output.state
                and self.current_temperature_c >= self.fan_on_c
            ):
                self.fan_output.set(True)
            elif (
                self.fan_output.state
                and self.current_temperature_c <= self.fan_off_c
            ):
                self.fan_output.set(False)
        else:
            self.fan_output.set(self.fan_manual_on)

    def temperature_text(self) -> str:
        if self.current_temperature_c is None:
            error = self.temperature_sensor.last_error
            return f"Unavailable{': ' + error if error else ''}"
        return f"{self.current_temperature_c:.2f} °C"

    def handle_alarm_sound(self, state: ChannelState) -> None:
        if not state.alarm_enabled or not state.alarm_sound_enabled:
            return
        pressure_mbar = state.sensor.to_mbar(state.corrected, state.unit)
        alarm = (
            state.lower_alarm_enabled and pressure_mbar < state.lower_alarm_mbar
        ) or (
            state.upper_alarm_enabled and pressure_mbar > state.upper_alarm_mbar
        )
        now = time.monotonic()
        if alarm and now - state.last_alarm_sound >= 2.0:
            QApplication.beep()
            state.last_alarm_sound = now


    def stop_recording(self) -> None:
        handle = self.csv_file
        self.recording = False
        self.csv_file = None
        self.csv_writer = None
        self.recording_header = []
        self.recording_keys = []
        self.recording_options = {}
        close_error = None
        if handle is not None:
            try:
                handle.flush()
            except (OSError, ValueError) as exc:
                close_error = exc
            try:
                handle.close()
            except (OSError, ValueError) as exc:
                close_error = close_error or exc
        if close_error is not None:
            logger.error("Could not finish recording: %s", close_error)
            if not self.recording_error:
                self.recording_error = str(close_error)
                message = f"The recording could not be fully saved:\n{close_error}"
                QTimer.singleShot(0, lambda: self._show_recording_error(message))
        if hasattr(self, "record_button"):
            self.record_button.setText("Record")
            self.record_button.setChecked(False)
            self.record_button.setProperty("recording", False)
            self.record_button.style().unpolish(self.record_button)
            self.record_button.style().polish(self.record_button)
        if hasattr(self, "status_recording"):
            self.update_status_bar()

    def apply_theme(self) -> None:
        themes = {
            "neutral": {
                "dark": ("#101214", "#1a1d20", "#343a40", "#292e33", "#ffffff", "#ffffff", "#121518", "#ffffff"),
                "light": ("#eceff2", "#ffffff", "#cfd5db", "#f3f5f7", "#000000", "#000000", "#fafbfc", "#000000"),
            },
            "ocean": {
                "dark": ("#07131d", "#0f2230", "#27516a", "#17364a", "#effaff", "#8db5c8", "#091923", "#36a9d6"),
                "light": ("#e8f3f8", "#ffffff", "#b5d5e3", "#e5f3f9", "#102833", "#557887", "#f7fcfe", "#167ca5"),
            },
            "forest": {
                "dark": ("#0b1510", "#14251b", "#315c42", "#1c3a29", "#f0fbf4", "#91b7a0", "#0d1b13", "#56bd7d"),
                "light": ("#eaf4ed", "#ffffff", "#bdd9c5", "#e8f4eb", "#173020", "#5d7e68", "#f8fcf9", "#2f8652"),
            },
            "aubergine": {
                "dark": ("#160e19", "#29182e", "#63456c", "#3b2442", "#fff4ff", "#bba0c0", "#1b111e", "#c080d3"),
                "light": ("#f2ebf4", "#ffffff", "#dbc4df", "#f3e9f5", "#321d36", "#806a85", "#fdf9fd", "#824c91"),
            },
            "warm": {
                "dark": ("#19120c", "#2b2118", "#6a4d32", "#3d2d20", "#fff8ef", "#c0a78d", "#1e160f", "#e09a52"),
                "light": ("#f5eee6", "#fffdf9", "#ddc7ae", "#f7ecdf", "#382518", "#846d59", "#fffaf5", "#a85e25"),
            },
        }

        def _hex_to_rgb(value: str) -> tuple[int, int, int]:
            value = value.lstrip("#")
            return tuple(int(value[i:i+2], 16) for i in (0, 2, 4))

        def _rgb_to_hex(rgb: tuple[int, int, int]) -> str:
            r, g, b = [max(0, min(255, int(round(c)))) for c in rgb]
            return f"#{r:02x}{g:02x}{b:02x}"

        def _blend(a: str, b: str, ratio: float) -> str:
            ar, ag, ab = _hex_to_rgb(a)
            br, bg, bb = _hex_to_rgb(b)
            return _rgb_to_hex((ar + (br - ar) * ratio, ag + (bg - ag) * ratio, ab + (bb - ab) * ratio))

        mode = "dark" if self.dark_mode else "light"
        window, card, border, button, text, muted, graph_bg, accent = themes.get(
            self.ui_theme, themes["ocean"]
        )[mode]

        checkbox_accent = (
            "#56616b"
            if self.ui_theme == "neutral" and self.dark_mode
            else accent
        )

        selected_text = "#101214" if self.ui_theme == "neutral" and self.dark_mode else "#ffffff"
        # Keep the large primary Power button legible in light and dark themes.
        accent_rgb = _hex_to_rgb(accent)
        linear_rgb = [
            component / 12.92 if component <= 0.04045 else ((component + 0.055) / 1.055) ** 2.4
            for component in (channel / 255 for channel in accent_rgb)
        ]
        accent_luminance = sum(weight * channel for weight, channel in zip((0.2126, 0.7152, 0.0722), linear_rgb))
        power_action_text = "#101214" if accent_luminance >= 0.18 else "#ffffff"
        strong_border = _blend(border, text, 0.32 if self.dark_mode else 0.18)
        card_top = _blend(card, "#ffffff", 0.07 if self.dark_mode else 0.55)
        card_bottom = _blend(card, window, 0.22 if self.dark_mode else 0.10)
        raised_top = _blend(button, "#ffffff", 0.11 if self.dark_mode else 0.68)
        raised_mid = _blend(button, card, 0.30)
        raised_bottom = _blend(button, window, 0.26 if self.dark_mode else 0.12)
        hover_top = _blend(accent, "#ffffff", 0.14 if self.dark_mode else 0.78)
        hover_bottom = _blend(button, accent, 0.24)
        inset_top = _blend(card, window, 0.12 if self.dark_mode else 0.04)
        inset_bottom = _blend(card, text, 0.04 if self.dark_mode else 0.01)
        tab_idle_top = _blend(button, "#ffffff", 0.06 if self.dark_mode else 0.72)
        tab_idle_bottom = _blend(card, window, 0.18 if self.dark_mode else 0.08)
        tab_selected_top = _blend(accent, "#ffffff", 0.12 if self.dark_mode else 0.84)
        tab_selected_mid = _blend(card, accent, 0.22)
        tab_selected_bottom = _blend(card, window, 0.08 if self.dark_mode else 0.00)
        panel_hover_border = _blend(accent, text, 0.12 if self.dark_mode else 0.20)
        status_bg = _blend(card, button, 0.35)

        ui = self.ui_scale
        stylesheet = f"""
            QWidget {{
                font-family: "Arial";
                font-size: {max(1, int(round(7.5 * ui)))}pt;
            }}
            QMainWindow, #centralWidget {{
                background: {window};
                color: {text};
            }}
            QToolTip {{
                background: {card_top};
                color: {text};
                border: 1px solid {strong_border};
                padding: 4px 6px;
            }}
            #headerCard, #smallCard {{
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {card_top},stop:0.46 {card},stop:1 {card_bottom});
                border: 1px solid {strong_border};
                border-radius: 14px;
            }}
            #smallCard[editable="true"] {{
                border: 2px solid {accent};
            }}
            #smallCard[editable="true"] #smallCaption {{
                color: {accent};
            }}
            #pumpActionButton {{
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {raised_top},stop:0.48 {raised_mid},stop:1 {raised_bottom});
                color: {text};
                border: 1px solid {strong_border};
                border-radius: 10px;
                padding: {int(round(5 * ui))}px {int(round(8 * ui))}px;
                font-weight: 750;
            }}
            #pumpActionButton:hover {{ border-color: {accent}; background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {hover_top},stop:1 {hover_bottom}); }}
            #pumpActionButton:pressed {{ padding-top: {int(round(6 * ui))}px; padding-bottom: {int(round(4 * ui))}px; background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {raised_bottom},stop:1 {raised_top}); }}
            #pumpActionButton:disabled {{ color: {muted}; }}
            #channelPanel {{
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {card_top},stop:0.42 {card},stop:1 {card_bottom});
                border: 2px solid {strong_border};
                border-radius: 18px;
            }}
            #channelPanel:hover {{
                border-color: {panel_hover_border};
            }}
            #channelSeparator {{
                background: {strong_border};
                border-radius: 2px;
            }}
            #channelSensor, #channelDetails, #smallCaption,
            #bigChannelDetail {{
                color: {muted};
            }}
            #bigChannelUnit {{
                color: {text};
                font-size: 52px;
                font-weight: 750;
            }}
            #degasBadge {{
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #d73d4e,stop:1 #9a1f2b);
                color: white;
                border: 1px solid #ff6670;
                border-radius: 7px;
                padding: {int(round(7 * ui))}px {int(round(12 * ui))}px;
                font-size: {int(round(11 * ui))}px;
                font-weight: 800;
            }}
            #degasBadge[degasKind="pending"] {{
                background: #4d5261;
                border-color: #aeb5c3;
                color: #ffffff;
            }}
            #degasBadge[degasKind="complete"] {{
                background: #246746;
                border-color: #69d59d;
                color: #ffffff;
            }}
            #degasBadge[degasKind="warning"] {{
                background: #6a3e14;
                border-color: #f6bc64;
                color: #ffffff;
            }}
            #detectionLabel {{
                color: {muted};
                font-size: {int(round(8 * ui))}px;
                line-height: 1.20;
                font-weight: 650;
                padding: 0 2px 2px 2px;
            }}
            #channelTitle {{
                color: {accent};
                font-size: {int(round(13 * ui))}px;
                font-weight: 800;
                letter-spacing: 1.0px;
            }}
            #smallCaption {{ font-size: 12px; font-weight: 700; }}
            #smallValue {{ color: {text}; font-size: 14px; }}
            #channelPressure {{
                color: {text};
                font-family: "DejaVu Sans Mono";
                font-size: {int(round(26 * self.pressure_scale))}px;
                font-weight: 800;
            }}
            #channelPressure[dualView="true"] {{
                font-size: 54px;
            }}
            #channelPressure[message="true"] {{
                font-family: "DejaVu Sans";
                font-size: 28px;
                font-weight: 800;
            }}
            #channelPressure[message="true"][dualView="true"] {{
                font-size: 24px;
            }}
            #bigChannelPressure {{
                color: {text};
                font-family: "DejaVu Sans Mono";
                font-size: 190px;
                font-weight: 800;
            }}
            #bigChannelPressure[dualView="true"] {{
                font-size: 86px;
            }}
            #bigChannelPressure[message="true"] {{
                font-family: "DejaVu Sans";
                font-size: 52px;
                font-weight: 800;
            }}
            #bigChannelPressure[message="true"][dualView="true"] {{
                font-size: 38px;
            }}
            #channelPressure[editable="true"],
            #bigChannelPressure[editable="true"] {{
                color: {accent};
            }}
            #channelPressure[warningType="low"],
            #bigChannelPressure[warningType="low"] {{ color: #ffb020; }}
            #channelPressure[warningType="high"],
            #bigChannelPressure[warningType="high"],
            #channelPressure[warningType="error"],
            #bigChannelPressure[warningType="error"] {{ color: #ff4f5e; }}
            #alarmContainer {{ border-radius: 10px; border: 2px solid #ff4f5e; background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #6b202b,stop:1 #431219); }}
            #alarmContainer[alarmType="low"] {{ border-color: #ffb020; background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #70401a,stop:1 #4c2b10); }}
            #alarmContainer[alarmType="high"], #alarmContainer[alarmType="error"] {{ border-color: #ff4f5e; background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #6b202b,stop:1 #431219); }}
            #channelAlarm {{ background: transparent; border: none; padding: {int(round(5 * ui))}px; font-weight: 750; color: #ffb0b7; }}
            #alarmContainer[alarmType="low"] #channelAlarm {{ color: #ffd08a; }}
            #alarmActionButton {{ padding: {int(round(5 * ui))}px {int(round(8 * ui))}px; border-radius: 7px; background: rgba(0,0,0,45); color: white; border: 1px solid rgba(255,255,255,110); }}
            #statusBarCard {{ background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 transparent,stop:0.18 {status_bg},stop:1 transparent); border-top: 1px solid {strong_border}; }}
            #statusItem, #statusItemLabel {{ color: {muted}; font-size: 12px; font-weight: 650; padding: 2px 4px; }}
            QPushButton#statusItem {{ background: transparent; border: none; border-radius: 6px; }}
            QPushButton#statusItem:hover {{ background: {button}; }}
            #statusItem[level="warn"], #statusItem[level="low"] {{ color: #ffb020; }}
            #statusItem[level="high"], #statusItem[level="error"] {{ color: #ff4f5e; }}
            #recordingStatus {{ color: #ff6670; font-size: 12px; font-weight: 800; }}
            #collapsibleHeader {{ text-align: left; padding: {int(round(7 * ui))}px {int(round(10 * ui))}px; border-radius: 9px 9px 0 0; border: 1px solid {strong_border}; background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {raised_top},stop:1 {raised_bottom}); font-weight: 750; }}
            #collapsibleHeader:unchecked {{ border-radius: 9px; }}
            #collapsibleBody {{ background: transparent; border-left: 1px solid {strong_border}; border-right: 1px solid {strong_border}; border-bottom: 1px solid {strong_border}; border-radius: 0 0 9px 9px; }}
            #graphScaleBadge {{
                color: {selected_text};
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {accent},stop:1 {hover_bottom});
                border: 1px solid {accent};
                border-radius: 7px;
                padding: 2px 8px;
                font-size: 10px;
                font-weight: 800;
            }}
            #statusDialogHeader {{
                color: {accent};
                font-size: 16px;
                font-weight: 800;
                letter-spacing: 1px;
                padding: 2px 2px 6px 2px;
            }}
            #statusTile {{
                border: 1px solid {strong_border};
                border-radius: 11px;
                background: qlineargradient(
                    x1:0, y1:0, x2:0, y2:1,
                    stop:0 {raised_top},
                    stop:0.44 {card_top},
                    stop:1 {card_bottom}
                );
            }}
            #statusTile QLabel {{
                background: transparent;
                border: none;
            }}
            #statusTileCaption {{
                background: transparent;
                border: none;
                color: {muted};
                font-size: 10px;
                font-weight: 750;
            }}
            #statusTileValue {{
                background: transparent;
                border: none;
                color: {text};
                font-size: 15px;
                font-weight: 700;
            }}
            #statusTilePrimaryValue {{
                background: transparent;
                border: none;
                color: {text};
                font-family: "DejaVu Sans Mono";
                font-size: 26px;
                font-weight: 800;
            }}
            #recordingsTable {{
                background: {card};
                alternate-background-color: {window};
                color: {text};
                border: 1px solid {strong_border};
                border-radius: 8px;
                gridline-color: {border};
                selection-background-color: {accent};
                selection-color: {selected_text};
            }}
            #recordingsTable::item:selected {{
                background: {accent};
                color: {selected_text};
                border-top: 1px solid {text};
                border-bottom: 1px solid {text};
            }}
            QPushButton {{
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {raised_top},stop:0.48 {raised_mid},stop:1 {raised_bottom});
                color: {text};
                border: 1px solid {strong_border};
                border-radius: 10px;
                padding: {int(round(8 * ui))}px {int(round(12 * ui))}px;
                font-weight: 700;
            }}
            QPushButton:hover {{
                border-color: {accent};
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {hover_top},stop:1 {hover_bottom});
            }}
            QPushButton:pressed {{
                padding-top: {int(round(9 * ui))}px;
                padding-bottom: {int(round(7 * ui))}px;
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {raised_bottom},stop:1 {raised_top});
            }}
            #powerDialogTitle {{
                color: {text};
                font-size: {int(round(13 * ui))}px;
                font-weight: 800;
                padding: 1px 2px 4px 2px;
            }}
            QPushButton#powerShutdownButton {{
                background: {accent};
                color: {power_action_text};
                border: 2px solid {accent};
                border-radius: 12px;
                font-size: {int(round(18 * ui))}px;
                font-weight: 800;
            }}
            QPushButton#powerShutdownButton:hover {{
                background: {_blend(accent, '#ffffff', 0.12)};
            }}
            QPushButton#powerSecondaryButton {{
                font-size: {int(round(11 * ui))}px;
                font-weight: 700;
            }}
            QPushButton#powerDesktopButton {{
                background: transparent;
                color: {muted};
                border: 1px solid {border};
                font-size: {int(round(10 * ui))}px;
                font-weight: 600;
            }}
            QPushButton#powerDesktopButton:hover {{
                border-color: {accent};
                color: {text};
                background: {raised_bottom};
            }}
            #powerDialogSeparator {{
                color: {border};
                background: {border};
                max-height: 1px;
            }}
            #headerButton {{
                font-size: 16px;
                padding: 5px 10px;
                border-radius: 8px;
            }}
            QPushButton[recording="true"] {{
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #d73d4e,stop:1 #9a1f2b);
                border-color: #ff6670;
                color: white;
            }}
            QDialog, QDialog QWidget, QScrollArea {{
                background: {window};
                color: {text};
            }}
            QLabel, QCheckBox, QGroupBox {{
                color: {text};
            }}
            QGroupBox {{
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {_blend(card,'#ffffff',0.03 if self.dark_mode else 0.45)},stop:1 {card_bottom});
                border: 1px solid {strong_border};
                border-radius: 10px;
                margin-top: {int(round(8 * ui))}px;
                padding-top: {int(round(11 * ui))}px;
                font-weight: 650;
            }}
            QGroupBox::title {{
                subcontrol-origin: border;
                subcontrol-position: top left;
                left: {int(round(12 * ui))}px;
                top: -{int(round(7 * ui))}px;
                padding: 0 {int(round(5 * ui))}px;
                background: {window};
                border: none;
                color: {text};
            }}
            QComboBox, QLineEdit, QTextEdit {{
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {inset_top},stop:1 {inset_bottom});
                color: {text};
                border: 1px solid {strong_border};
                border-radius: 8px;
                padding: {int(round(7 * ui))}px;
                selection-background-color: {accent};
                selection-color: {selected_text};
            }}
            QComboBox:hover, QLineEdit:hover, QTextEdit:hover {{
                border-color: {accent};
            }}
            QComboBox:focus, QLineEdit:focus, QTextEdit:focus {{
                border: 2px solid {accent};
                padding: {max(1, int(round(6 * ui)))}px;
            }}
            QComboBox:disabled, QLineEdit:disabled {{
                background: {window};
                color: {muted};
                border: 1px solid {border};
            }}
            QCheckBox {{
                spacing: {int(round(8 * ui))}px;
                color: {text};
            }}
            QCheckBox::indicator {{
                width: {int(round(18 * ui))}px;
                height: {int(round(18 * ui))}px;
                border: 2px solid {strong_border};
                border-radius: 5px;
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {card_top},stop:1 {card_bottom});
            }}
            QCheckBox::indicator:hover {{
                border: 2px solid {checkbox_accent};
            }}
            QCheckBox::indicator:checked {{
                border: 2px solid {checkbox_accent};
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {_blend(checkbox_accent,'#ffffff',0.12 if self.dark_mode else 0.82)},stop:1 {checkbox_accent});
                image: url("{CHECKMARK_ASSET}");
            }}
            QCheckBox::indicator:disabled {{
                border: 2px solid {muted};
                background: {card};
            }}
            QComboBox QAbstractItemView {{
                background: {card};
                color: {text};
                border: 1px solid {strong_border};
                selection-background-color: {accent};
                selection-color: {selected_text};
            }}
            QComboBox::drop-down {{
                width: {int(round(26 * ui))}px;
                border-left: 1px solid {border};
                background: transparent;
                border-top-right-radius: 8px;
                border-bottom-right-radius: 8px;
            }}
            QTabWidget::pane {{ border: 1px solid {strong_border}; border-radius: 12px; top: -1px; background: transparent; }}
            QTabBar::tab {{ color: {text}; min-width: {int(round(96 * ui))}px; padding: {int(round(8 * ui))}px {int(round(15 * ui))}px; margin-right: 4px; margin-top: 6px; border: 1px solid {strong_border}; border-bottom: 1px solid {strong_border}; border-top-left-radius: 12px; border-top-right-radius: 12px; background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {tab_idle_top},stop:0.55 {raised_mid},stop:1 {tab_idle_bottom}); font-weight: 700; }}
            QTabBar::tab:hover {{ border-color: {accent}; background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {hover_top},stop:1 {hover_bottom}); }}
            QTabBar::tab:selected {{ margin-top: 0; padding-top: {int(round(11 * ui))}px; border-color: {accent}; border-bottom: 3px solid {accent}; background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {tab_selected_top},stop:0.52 {tab_selected_mid},stop:1 {tab_selected_bottom}); font-weight: 800; }}
            QDialog#touchSelectionDialog {{
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,
                    stop:0 {card_top},stop:1 {card_bottom});
                color: {text};
                border: 2px solid {strong_border};
                border-radius: 15px;
            }}
            #touchSelectionTitle {{
                color: {text};
                font-size: {int(round(12 * ui))}px;
                font-weight: 800;
                padding: 2px 4px 5px 4px;
            }}
            QScrollArea#touchSelectionScroll {{
                background: transparent;
                border: none;
            }}
            QWidget#touchSelectionViewport {{
                background: transparent;
                border: none;
            }}
            QWidget#touchSelectionOptions {{
                background: {card};
                color: {text};
                border: 1px solid {border};
                border-radius: 10px;
            }}
            QPushButton#touchSelectionOption {{
                text-align: left;
                padding: 0px 14px;
                margin: 0px;
                border: 2px solid {strong_border};
                border-radius: 11px;
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {raised_top},stop:1 {raised_bottom});
                color: {text};
                font-size: {max(22, int(round(12 * ui)))}px;
                font-weight: 750;
            }}
            QPushButton#touchSelectionOption:hover {{
                border-color: {accent};
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {hover_top},stop:1 {hover_bottom});
            }}
            QPushButton#touchSelectionOption[current="true"] {{
                background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 {tab_selected_top},stop:1 {tab_selected_mid});
                border: 2px solid {accent};
                color: {text};
                font-weight: 800;
            }}
            QPushButton#touchSelectionOption:disabled {{
                color: {muted};
                border-color: {border};
                background: {window};
            }}
            QPushButton#touchSelectionCancel {{
                min-width: 110px;
                min-height: 0px;
                padding: 0px 14px;
                font-size: {int(round(11 * ui))}px;
                font-weight: 700;
            }}
            QScrollArea {{ border: none; }}
            QScrollBar:vertical {{ background: transparent; width: {int(round(13 * ui))}px; margin: 2px; }}
            QScrollBar::handle:vertical {{ background: {_blend(border, accent, 0.28)}; min-height: 26px; border-radius: {int(round(6 * ui))}px; border: 1px solid {strong_border}; }}
            QScrollBar::handle:vertical:hover {{ background: {_blend(accent, '#ffffff', 0.18 if self.dark_mode else 0.72)}; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; background: transparent; border: none; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
            QScrollBar:horizontal {{ background: transparent; height: {int(round(13 * ui))}px; margin: 2px; }}
            QScrollBar::handle:horizontal {{ background: {_blend(border, accent, 0.28)}; min-width: 26px; border-radius: {int(round(6 * ui))}px; border: 1px solid {strong_border}; }}
            QScrollBar::handle:horizontal:hover {{ background: {_blend(accent, '#ffffff', 0.18 if self.dark_mode else 0.72)}; }}
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; background: transparent; border: none; }}
            QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}
        """
        self.setStyleSheet(stylesheet)
        for panel in self.panels:
            panel.set_graph_background(graph_bg, text, muted)
            panel.big_pressure.request_fit()



class GaugeController(PressureMonitor):
    """Current V2 application with gauge, custom analog and generic RS485 device modes."""

    def __init__(self) -> None:
        QMainWindow.__init__(self)
        self.config = self.load_config()
        self._config_writer = SettingsWriter(CONFIG_PATH, CONFIG_BACKUP_PATH)
        self.sensor_profiles: dict[str, SensorProfile] = {}
        self.sensor_profile_load_errors = self.reload_sensor_profiles()
        self.rs485_profiles = self.load_rs485_profiles()
        self.custom_sensor_profiles = self.load_custom_sensor_profiles()
        self.divider_ratio = VOLTAGE_DIVIDER_RATIO
        self.divider_multiplier = VOLTAGE_DIVIDER_MULTIPLIER
        input_mode = str(self.config.get("input_mode", "hardware")).strip().lower()
        self.hardware_mode = input_mode in {"hardware", "ads1115", "real"}
        self.requested_input_mode = "hardware" if self.hardware_mode else "simulation"
        self.input_mode_restart_required = False
        # V2.2 uses two ADS1115s. Gauge measurements are differential AIN0-AIN1
        # on each ADC; gauge-identification inputs are single-ended AIN2.
        self.source = ADS1115Source(ADS1115_GAIN) if self.hardware_mode else DualSimulator(self.divider_ratio)
        self.identifier = GaugeIdentifier(self.sensor_profiles)

        serial_devices = list(self.config.get("serial_devices", DEFAULT_SERIAL_DEVICES))
        while len(serial_devices) < 2: serial_devices.append(DEFAULT_SERIAL_DEVICES[1])
        self.serial_ports = [SerialGaugePort(0,serial_devices[0],simulation=not self.hardware_mode),SerialGaugePort(1,serial_devices[1],simulation=not self.hardware_mode)]
        self.rs485_port = PfeifferVacuumRS485Port(
            serial_devices[1],
            simulation=not self.hardware_mode,
        )

        self.edwards_port = EdwardsSerial(self.rs485_port.exchange_ascii, simulation=not self.hardware_mode)
        self.rs485_worker = IOWorker("rs485-io")
        self._rs485_scan_cancel = threading.Event()
        self._rs485_scan_future = None
        self._rs485_poll_future = None
        self._rs485_command_future = None
        self._rs485_command_context: dict[str, Any] | None = None
        self._closing = False

        self.temperature_sensor = TMP112Reader(
            simulation=not self.hardware_mode,
            address=TMP112_ADDRESS,
        )
        self.fan_output = FanOutput(
            simulation=not self.hardware_mode,
            gpio=int(self.config.get("fan_gpio", FAN_GPIO)),
        )
        self.current_temperature_c=None; self.fan_auto=bool(self.config.get("fan_auto",True)); self.fan_on_c=float(self.config.get("fan_on_c",45.0)); self.fan_off_c=float(self.config.get("fan_off_c",40.0)); self.fan_manual_on=bool(self.config.get("fan_manual_on",False))

        channel_configs=list(self.config.get("channels",[{},{}]));
        while len(channel_configs)<2: channel_configs.append({})
        self.channels=[ChannelState(0,self.sensor_profiles,channel_configs[0]),ChannelState(1,self.sensor_profiles,channel_configs[1])]
        for channel in self.channels: channel.window=self

        self.display_mode=self.config.get("display_mode","both"); self.ui_theme=self.config.get("ui_theme","ocean"); self.dark_mode=bool(self.config.get("dark_mode",True)); self.ui_scale=float(self.config.get("ui_scale",2.0)); self.pressure_scale=float(self.config.get("pressure_scale",3.0)); self.no_gauge_threshold=float(self.config.get("no_gauge_voltage_threshold",0.02)); self.no_gauge_delay=float(self.config.get("no_gauge_delay_seconds",3.0))
        self.alarm_buzzer_enabled = bool(self.config.get("alarm_buzzer_enabled", True))
        self.alarm_audio_enabled = bool(self.config.get("alarm_audio_enabled", False))
        self.alarm_audio_volume = float(self.config.get("alarm_audio_volume", 0.70))
        self.recording_mode = str(self.config.get("recording_mode", "standard"))
        if self.recording_mode not in {"standard", "diagnostic"}: self.recording_mode = "standard"
        self.record_include_environment = bool(self.config.get("record_include_environment", True))
        self.record_include_status = bool(self.config.get("record_include_status", True))
        self.record_include_sensor_voltage = bool(self.config.get("record_include_sensor_voltage", False))
        self.record_include_gas_calibration = bool(self.config.get("record_include_gas_calibration", False))
        self.record_include_rs485_secondary = bool(self.config.get("record_include_rs485_secondary", True))
        self.csv_file = None
        self.csv_writer = None
        self.recording = False
        self.record_start = 0.0
        self.recording_options = {}
        self.recording_error = ""
        self.recording_header: list[str] = []
        self.recording_keys: list[str] = []
        self.recording_name = ""
        RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)

        # Semantic alarm-event history is internal in v70. It is the basis for
        # later ALARM_TRIGGERED / ACKNOWLEDGED / DISMISSED / CLEARED CSV events.
        self.alarm_event_history = deque(maxlen=1000)
        self.alarm_manager = AlarmOutputManager(
            self,
            int(self.config.get("buzzer_gpio", BUZZER_GPIO)),
            simulation=not self.hardware_mode,
            buzzer_enabled=self.alarm_buzzer_enabled,
            audio_enabled=self.alarm_audio_enabled,
            audio_volume=self.alarm_audio_volume,
        )
        self.build_ui()
        self.apply_all_settings()
        self.configure_channel_interfaces(
            [c.channel_mode for c in self.channels],
            startup=True,
        )

        # Measurement cadence remains independent from graph rendering.
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_measurements)
        self.timer.start(
            int(self.config.get("sample_interval_ms", 250))
        )

        render_interval_ms = int(
            self.config.get("graph_render_interval_ms", 33)
        )
        render_interval_ms = max(
            16,
            min(100, render_interval_ms),
        )
        self.graph_render_timer = QTimer(self)
        self.graph_render_timer.setTimerType(
            Qt.TimerType.PreciseTimer
        )
        self.graph_render_timer.timeout.connect(
            self.render_graphs
        )
        self.graph_render_timer.start(render_interval_ms)

        self.environment_timer = QTimer(self)
        self.environment_timer.timeout.connect(
            self.update_environment
        )
        self.environment_timer.start(1000)
        self.update_environment()
        self.setWindowTitle(APP_TITLE)
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        if available is not None:
            self.resize(min(1280, available.width()), min(720, available.height()))
        else:
            self.resize(1280, 720)

    def load_custom_sensor_profiles(
        self,
    ) -> dict[str, dict[str, Any]]:
        CUSTOM_SENSOR_DIR.mkdir(exist_ok=True)
        profiles: dict[str, dict[str, Any]] = {}

        for path in sorted(CUSTOM_SENSOR_DIR.glob("*.json")):
            if path.name.startswith("."):
                continue

            try:
                document = json.loads(
                    path.read_text(encoding="utf-8")
                )
                data = validate_custom_sensor_profile_document(
                    document,
                    fallback_name=path.stem,
                )
                profiles[path.stem] = data

            except Exception as exc:
                logger.warning(
                    "Ignored custom sensor profile %s: %s",
                    path.name,
                    exc,
                )

        return profiles

    def custom_profile_key_for_name(self, name: str) -> str | None:
        target = name.strip().casefold()
        for key, profile in self.custom_sensor_profiles.items():
            if str(profile.get("name", key)).strip().casefold() == target:
                return key
        return None

    @staticmethod
    def _custom_profile_filename(name: str) -> str:
        safe = "".join(
            ch if ch.isalnum() or ch in "-_" else "_"
            for ch in name.strip()
        ).strip("_")
        return safe or "custom_sensor"

    def save_custom_sensor_profile(self, payload: dict[str, Any], key_override: str | None = None) -> str:
        CUSTOM_SENSOR_DIR.mkdir(exist_ok=True)
        payload = validate_custom_sensor_profile_document(payload, fallback_name="Custom sensor")
        name = str(payload.get("name", "Custom sensor")).strip()
        key = key_override or self._custom_profile_filename(name)
        path = CUSTOM_SENSOR_DIR / f"{key}.json"
        atomic_write_json(path, payload)
        self.custom_sensor_profiles = self.load_custom_sensor_profiles()
        return key

    def save_rs485_profile_document(self, payload: dict[str, Any], key_override: str | None = None) -> str:
        RS485_DEVICE_DIR.mkdir(exist_ok=True)
        key, payload = validate_rs485_profile_document(payload, fallback_key=key_override or str(payload.get("key", "profile")))
        key = key_override or key
        payload = dict(payload); payload["key"] = key
        atomic_write_json(RS485_DEVICE_DIR / f"{key}.json", payload)
        self.rs485_profiles = self.load_rs485_profiles()
        return key

    def delete_rs485_profile(self, key: str) -> None:
        path = RS485_DEVICE_DIR / f"{key}.json"
        if path.exists(): path.unlink()
        self.rs485_profiles = self.load_rs485_profiles()

    def delete_custom_sensor_profile(self, key: str) -> None:
        path = CUSTOM_SENSOR_DIR / f"{key}.json"
        if path.exists():
            path.unlink()
            path.with_suffix(".metadata.json").unlink(missing_ok=True)
        self.custom_sensor_profiles = self.load_custom_sensor_profiles()

    def load_rs485_profiles(
        self,
    ) -> dict[str, RS485DeviceProfile]:
        RS485_DEVICE_DIR.mkdir(exist_ok=True)
        profiles: dict[str, RS485DeviceProfile] = {}

        for path in sorted(RS485_DEVICE_DIR.glob("*.json")):
            if path.name.startswith("."):
                continue

            try:
                document = json.loads(
                    path.read_text(encoding="utf-8")
                )
                key, data = validate_rs485_profile_document(
                    document,
                    fallback_key=path.stem,
                )
                profiles[key] = RS485DeviceProfile(key, data)

            except Exception as exc:
                logger.warning(
                    "Ignored RS485 device profile %s: %s",
                    path.name,
                    exc,
                )

        return profiles

    def rs485_profile_for(self, device_name: str) -> RS485DeviceProfile | None:
        for profile in self.rs485_profiles.values():
            if profile.matches(device_name): return profile
        return None

    def rs485_fallback_profile(self, state=None) -> RS485DeviceProfile | None:
        protocol = state.rs485_protocol if state is not None else "pfeiffer_vacuum"
        return next((p for p in self.rs485_profiles.values() if p.data.get("protocol") == protocol), None)

    def rs485_profile(self, state):
        profile = self.rs485_profiles.get(state.rs485_profile_key)
        if profile and profile.data.get("protocol") == state.rs485_protocol:
            return profile
        return self.rs485_fallback_profile(state)

    def rs485_error_parameter(self, state):
        return 827 if state.rs485_protocol == EDWARDS_PROTOCOL else 303

    def open_edwards_control(self):
        # Advanced may be opened from within Settings. Keep every nested
        # modal dialog above the active Settings window, not behind it.
        dialog_parent = QApplication.activeModalWidget() or self
        state = self.channels[1]
        if state.channel_mode != ChannelMode.RS485_DEVICE or state.rs485_protocol != EDWARDS_PROTOCOL:
            QMessageBox.information(dialog_parent, "Edwards pump", "Select Edwards in Channel 2 RS485 settings and apply first.")
            return
        if not state.rs485_connected or state.rs485_address is None:
            QMessageBox.information(dialog_parent, "Edwards pump", "Connect to the Edwards pump before opening controls.")
            return
        EdwardsControlDialog(self, dialog_parent).exec()

    def open_pfeiffer_advanced(self):
        dialog_parent = QApplication.activeModalWidget() or self
        state = self.channels[1]
        if state.channel_mode != ChannelMode.RS485_DEVICE or state.rs485_protocol != "pfeiffer_vacuum":
            QMessageBox.information(dialog_parent, "Pfeiffer pump", "Select Pfeiffer Vacuum in Channel 2 RS485 settings and apply first.")
            return
        if not state.rs485_connected or state.rs485_address is None:
            QMessageBox.information(dialog_parent, "Pfeiffer pump", "Connect to the Pfeiffer device before opening Advanced controls.")
            return
        PfeifferAdvancedDialog(self, dialog_parent).exec()

    def record_edwards_command(self, obj, value, result):
        logger.info("Edwards CH2 %s %s: %s", obj, value, result)
        if self.recording:
            self._write_record_dict({"timestamp": datetime.now().isoformat(timespec="milliseconds"),
                "elapsed_s": f"{time.monotonic()-self.record_start:.3f}", "record_type": "COMMAND",
                "event_channel": 2, "event_type": "EDWARDS_COMMAND", "event_kind": obj,
                "event_text": f"{obj} {value}: {result}"})

    def normalize_rs485_dashboard_selection(
        self, state: ChannelState, profile: RS485DeviceProfile | None = None
    ) -> None:
        """Keep the normal dashboard on operational values only.

        Advanced/service parameters remain in the device profile and can still
        be read or changed from the Advanced dialogs, but an older config must
        not silently keep them as primary/secondary dashboard cards.
        """
        profile = profile or self.rs485_profile(state)
        if profile is None:
            return
        dashboard = set(profile.parameters_for_scope("dashboard"))
        alarm = set(profile.parameters_for_scope("alarm"))
        if not dashboard:
            return
        if state.pump_primary_param not in dashboard:
            state.pump_primary_param = (
                profile.default_primary
                if profile.default_primary in dashboard
                else next(iter(sorted(dashboard)))
            )
        defaults = [p for p in profile.default_secondary if p in dashboard]
        normalized: list[int | None] = []
        for index, parameter in enumerate(state.pump_secondary_params[:3]):
            if parameter in dashboard:
                normalized.append(parameter)
            elif index < len(defaults):
                normalized.append(defaults[index])
            else:
                normalized.append(None)
        while len(normalized) < 3:
            normalized.append(defaults[len(normalized)] if len(normalized) < len(defaults) else None)
        state.pump_secondary_params = normalized
        if alarm and state.pump_alarm_parameter not in alarm:
            state.pump_alarm_parameter = (
                profile.default_alarm_parameter
                if profile.default_alarm_parameter in alarm
                else next(iter(sorted(alarm)))
            )

    def rs485_parameter_meta(self, state: ChannelState, parameter: int) -> dict[str,Any]:
        profile=self.rs485_profile(state)
        if profile and parameter in profile.parameters: return profile.parameters[parameter]
        return {"name":f"P{parameter:03d}","unit":"","data_type":1,"numeric":True,"decimals":2}

    def rs485_parameter_choices(
        self,
        state: ChannelState,
        include_text: bool = False,
        *,
        scope: str = "dashboard",
    ) -> list[tuple[str, int]]:
        profile = self.rs485_profile(state)
        if not profile:
            return []
        result = []
        for parameter in profile.parameters_for_scope(scope):
            meta = profile.parameters[parameter]
            if not meta.get("display", True):
                continue
            if not include_text and not meta.get("numeric", False):
                continue
            unit = str(meta.get("unit", ""))
            label = f"{meta.get('name', f'P{parameter:03d}')} [P:{parameter:03d}]"
            if unit:
                label += f" ({unit})"
            if meta.get("control") and meta.get("dashboard_control", False):
                label += " · editable"
            result.append((label, parameter))
        return result

    def rs485_axis_title(self, state: ChannelState, parameter: int) -> str:
        meta=self.rs485_parameter_meta(state,parameter); unit=str(meta.get("unit","")); return f"{meta.get('name',f'P{parameter:03d}')} ({unit})" if unit else str(meta.get("name",f"P{parameter:03d}"))

    @staticmethod
    def format_rs485_value(value: Any, meta: dict[str,Any], include_unit: bool=True) -> str:
        if value is None:
            return "—"
        unit = str(meta.get("unit", ""))
        control = meta.get("control") or {}
        value_format = str(meta.get("format", ""))
        if value_format == "edwards_fault":
            text = edwards_fault_text(value)
        elif value_format == "hex16" and isinstance(value, (int, float)):
            text = f"0x{int(value):04X}"
        elif control.get("kind") == "enum":
            options = {str(k): str(v) for k, v in control.get("options", {}).items()}
            try:
                key = str(int(value))
            except (TypeError, ValueError):
                key = str(value)
            text = options.get(key, key)
        elif value_format == "bool01" or control.get("kind") == "toggle":
            text = "ON" if bool(value) else "OFF"
        elif isinstance(value, bool):
            text = "ON" if value else "OFF"
        elif isinstance(value, (int, float)):
            decimals = int(meta.get("decimals", 0))
            text = f"{value:.{decimals}f}" if decimals > 0 else f"{value:.0f}"
        else:
            text = str(value)
        return f"{text} {unit}".strip() if include_unit and unit else text


    def build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("centralWidget")
        root = QVBoxLayout(central)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(8)

        header = QWidget()
        header.setObjectName("headerCard")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(10, 3, 10, 3)
        self.settings_button = QPushButton("Settings")
        self.settings_button.setObjectName("headerButton")
        self.settings_button.clicked.connect(self.open_settings)
        self.record_button = QPushButton("Record")
        self.record_button.setObjectName("headerButton")
        self.record_button.setCheckable(True)
        self.record_button.clicked.connect(self.toggle_recording)
        self.recordings_button = QPushButton("Recordings")
        self.recordings_button.setObjectName("headerButton")
        self.recordings_button.clicked.connect(self.open_recordings)
        self.power_button = QPushButton("Power")
        self.power_button.setObjectName("headerButton")
        self.power_button.clicked.connect(self.show_power_menu)
        hl.addStretch(1)
        hl.addWidget(self.settings_button)
        hl.addWidget(self.record_button)
        hl.addWidget(self.recordings_button)
        hl.addWidget(self.power_button)

        self.panels_container = QWidget()
        self.panels_layout = QHBoxLayout(self.panels_container)
        self.panels_layout.setContentsMargins(0, 0, 0, 0)
        self.panels_layout.setSpacing(12)
        self.panels = [ChannelPanel(self.channels[0]), ChannelPanel(self.channels[1])]
        for panel in self.panels:
            panel.setMinimumWidth(0)
            panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.panels_container.setMinimumWidth(0)
        self.panels_container.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.panels_layout.addWidget(self.panels[0], 1)
        self.channel_separator = QWidget()
        self.channel_separator.setObjectName("channelSeparator")
        self.channel_separator.setFixedWidth(4)
        self.panels_layout.addWidget(self.channel_separator)
        self.panels_layout.addWidget(self.panels[1], 1)
        self.panels_layout.setStretch(0, 1)
        self.panels_layout.setStretch(2, 1)

        self.status_bar_widget = QWidget()
        self.status_bar_widget.setObjectName("statusBarCard")
        sl = QHBoxLayout(self.status_bar_widget)
        sl.setContentsMargins(10, 2, 10, 2)
        sl.setSpacing(14)
        self.status_channel_labels = []
        for index in range(2):
            button = QPushButton(f"CH{index + 1} ●")
            button.setObjectName("statusItem")
            button.setProperty("level", "idle")
            button.clicked.connect(
                lambda checked=False, i=index: self.show_channel_status(i)
            )
            self.status_channel_labels.append(button)
            sl.addWidget(button)

        sl.addStretch()
        self.status_temperature = QLabel("TEMP —")
        self.status_temperature.setObjectName("statusItemLabel")
        self.status_fan = QLabel("FAN OFF")
        self.status_fan.setObjectName("statusItemLabel")
        self.status_recording = QLabel()
        self.status_recording.setObjectName("recordingStatus")
        self.status_recording.hide()
        sl.addWidget(self.status_temperature)
        sl.addWidget(self.status_fan)
        sl.addWidget(self.status_recording)

        root.addWidget(header)
        root.addWidget(self.panels_container, 1)
        root.addWidget(self.status_bar_widget)
        self.setCentralWidget(central)
        self.update_status_bar()

    def open_recordings(self) -> None:
        RecordingsDialog(self).exec()

    def show_channel_status(self, channel_index: int) -> None:
        ChannelStatusDialog(self, channel_index).exec()

    def mute_alarm(self) -> None:
        """Legacy compatibility hook; the current UI uses Acknowledge."""
        self.alarm_manager.mute()

    def _record_alarm_event(self, channel_index: int, event) -> None:
        self.alarm_event_history.append((channel_index,event)); logger.info("CH%d %s kind=%s text=%s",channel_index+1,event.event_type,event.kind,event.text)
        if self.recording and self.csv_writer:self._write_event_record(channel_index,event)

    def acknowledge_alarm(self, channel_index: int) -> None:
        state=self.channels[channel_index]; event=state.alarm_runtime.acknowledge()
        if event is None:return
        self._record_alarm_event(channel_index,event); self.panels[channel_index].refresh_alarm_ui(); self.update_alarm_output(); self.update_status_bar()

    def dismiss_alarm(self, channel_index: int) -> None:
        state = self.channels[channel_index]
        if state.alarm_runtime.condition is None:
            return
        box = QMessageBox(self)
        box.setWindowTitle("Dismiss current alarm?")
        box.setText("This alarm will no longer be shown.")
        dismiss_button = box.addButton("Dismiss", QMessageBox.ButtonRole.DestructiveRole)
        cancel_button = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel_button)
        box.exec()
        if box.clickedButton() != dismiss_button:
            return
        event = state.alarm_runtime.dismiss()
        if event is None:
            return
        self._record_alarm_event(channel_index, event)
        self.panels[channel_index].refresh_alarm_ui()
        self.update_alarm_output()
        self.update_status_bar()

    def update_alarm_output(self) -> None:
        audible=[]
        for state in self.channels:
            condition=state.alarm_runtime.audible_condition
            if condition is not None and state.alarm_sound_enabled:audible.append(condition.kind)
        self.alarm_manager.set_active(highest_priority_alarm(audible))

    @staticmethod
    def _format_duration(seconds: float) -> str:
        total=max(0,int(seconds)); hours,rem=divmod(total,3600); minutes,sec=divmod(rem,60); return f"{hours:02d}:{minutes:02d}:{sec:02d}"


    def update_status_bar(self) -> None:
        if not hasattr(self, "status_channel_labels"):
            return

        for state, label in zip(
            self.channels,
            self.status_channel_labels,
        ):
            visible = state.alarm_runtime.visible_condition
            if visible is not None:
                level = visible.kind
            elif state.status == MeasurementStatus.OK:
                level = "ok"
            elif state.status in {
                MeasurementStatus.INITIALIZING,
                MeasurementStatus.RS485_SCANNING,
                MeasurementStatus.RS485_WAITING_DATA,
            }:
                level = "idle"
            elif state.status in {
                MeasurementStatus.OUTSIDE_SENSOR_RANGE,
                MeasurementStatus.NO_GAUGE,
                MeasurementStatus.GAUGE_ID_NOT_FOUND,
            }:
                level = "warn"
            else:
                level = "error"

            label_text = f"CH{state.index + 1} ●"
            if label.text() != label_text:
                label.setText(label_text)

            if label.property("level") != level:
                label.setProperty("level", level)
                label.style().unpolish(label)
                label.style().polish(label)

            tooltip = (
                f"Measurement: {state.status}\n"
                f"Connection: {state.connection_status}"
            )
            if label.toolTip() != tooltip:
                label.setToolTip(tooltip)

        temperature_text = (
            "TEMP —"
            if self.current_temperature_c is None
            else f"{self.current_temperature_c:.1f} °C"
        )
        if self.status_temperature.text() != temperature_text:
            self.status_temperature.setText(temperature_text)

        fan_text = "FAN ON" if self.fan_output.state else "FAN OFF"
        if self.status_fan.text() != fan_text:
            self.status_fan.setText(fan_text)

        if self.recording:
            recording_text = (
                "● REC "
                + self._format_duration(
                    time.monotonic() - self.record_start
                )
            )
            if self.status_recording.text() != recording_text:
                self.status_recording.setText(recording_text)
            self.status_recording.show()
        else:
            self.status_recording.hide()


    def remote_snapshot(self) -> dict[str, Any]:
        """JSON-safe live state used later by the Ethernet desktop client."""

        channels = []
        for state in self.channels:
            value = state.current_value
            if isinstance(value, float) and not math.isfinite(value):
                value = None
            channels.append(
                {
                    "channel": state.index + 1,
                    "mode": state.channel_mode,
                    "device": (
                        state.sensor.name
                        if state.channel_mode == ChannelMode.VACUUM_GAUGE
                        else (
                            state.custom_name
                            if state.channel_mode == ChannelMode.CUSTOM_ANALOG
                            else state.rs485_device_name
                        )
                    ),
                    "measurement_status": state.status,
                    "primary_cached": state.primary_cached,
                    "primary_age_s": (state.rs485_value_age(state.pump_primary_param)
                        if state.channel_mode == ChannelMode.RS485_DEVICE and state.pump_primary_param in state.pump_value_times else None),
                    "connection_status": state.connection_status,
                    "name": state.current_name,
                    "value": value,
                    "unit": state.current_unit,
                    "alarm": state.active_alarm_kind,
                }
            )

        elapsed = (
            time.monotonic() - self.record_start
            if self.recording
            else 0.0
        )
        return build_remote_snapshot(
            channels=channels,
            temperature_c=self.current_temperature_c,
            fan_on=self.fan_output.state,
            recording=self.recording,
            recording_elapsed_s=elapsed,
        )
    def exit_to_desktop(self) -> None:
        """Close cleanly, exposing the desktop behind the kiosk window.

        This also stops software monitoring and alarms. closeEvent handles
        saving settings, finalizing recordings and closing interfaces.
        """
        result = QMessageBox.question(
            self,
            "Exit to Desktop",
            "Close the Gauge Controller and return to the Raspberry Pi desktop?\n\n"
            "Measurement monitoring and software alarms will stop. "
            "A running recording will be finalized.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if result == QMessageBox.StandardButton.Yes:
            self.close()

    def show_power_menu(self) -> None:
        """Touch-friendly power actions, with maintenance access last."""

        shutdown_action = 10
        restart_action = 11
        desktop_action = 12

        dialog = QDialog(self)
        dialog.setObjectName("powerActionDialog")
        dialog.setWindowTitle("Power")
        dialog.setModal(True)
        dialog.setMinimumWidth(330)

        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        heading = QLabel("Power options")
        heading.setObjectName("powerDialogTitle")
        layout.addWidget(heading)

        # Shutdown is the principal action and spans the full dialog width.
        shutdown = QPushButton("Shutdown")
        shutdown.setObjectName("powerShutdownButton")
        shutdown.setMinimumHeight(int(round(68 * self.ui_scale)))
        shutdown.clicked.connect(lambda: dialog.done(shutdown_action))
        layout.addWidget(shutdown)

        secondary = QHBoxLayout()
        secondary.setSpacing(10)
        restart = QPushButton("Restart")
        restart.setObjectName("powerSecondaryButton")
        restart.setMinimumHeight(int(round(42 * self.ui_scale)))
        restart.clicked.connect(lambda: dialog.done(restart_action))
        secondary.addWidget(restart, 1)

        cancel = QPushButton("Cancel")
        cancel.setObjectName("powerSecondaryButton")
        cancel.setMinimumHeight(int(round(42 * self.ui_scale)))
        cancel.clicked.connect(dialog.reject)
        cancel.setDefault(True)
        secondary.addWidget(cancel, 1)
        layout.addLayout(secondary)

        separator = QFrame()
        separator.setFrameShape(QFrame.Shape.HLine)
        separator.setObjectName("powerDialogSeparator")
        layout.addWidget(separator)

        # Rarely needed: keep the desktop exit visually secondary and last.
        desktop = QPushButton("Exit to Desktop")
        desktop.setObjectName("powerDesktopButton")
        desktop.setMinimumHeight(int(round(38 * self.ui_scale)))
        desktop.clicked.connect(lambda: dialog.done(desktop_action))
        layout.addWidget(desktop)

        action = dialog.exec()
        if action == desktop_action:
            self.exit_to_desktop()
            return
        if action not in (shutdown_action, restart_action):
            return
        if not self._running_on_raspberry_pi():
            QMessageBox.information(self, "Power", "System shutdown and restart are enabled only when the application is running on a Raspberry Pi.")
            return
        command = "poweroff" if action == shutdown_action else "reboot"
        try:
            subprocess.Popen(["systemctl", command], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as exc:
            QMessageBox.critical(self, "Power", f"Could not request {command}:\n{exc}")

    @staticmethod
    def _running_on_raspberry_pi() -> bool:
        try:model=Path("/proc/device-tree/model").read_text(encoding="utf-8",errors="ignore")
        except OSError:return False
        return "Raspberry Pi" in model

    @staticmethod
    def _recording_event_columns() -> list[str]:
        return ["record_type", "event_channel", "event_type", "event_kind", "event_text"]


    @staticmethod
    def _friendly_diagnostic_header(key: str) -> str:
        direct = {
            "timestamp": "Timestamp",
            "elapsed_s": "Elapsed Time [s]",
            "pcb_temperature_C": "PCB Temperature [°C]",
            "fan_on": "Fan On",
            "record_type": "Record Type",
            "event_channel": "Event Channel",
            "event_type": "Event Type",
            "event_kind": "Event Kind",
            "event_text": "Event Text",
        }
        if key in direct:
            return direct[key]
        match = re.fullmatch(r"ch([12])_(.+)", key)
        if not match:
            return key.replace("_", " ").title()
        channel = match.group(1)
        field = match.group(2)
        names = {
            "mode": "Mode",
            "device": "Device",
            "source": "Source",
            "status": "Status",
            "alarm": "Alarm",
            "adc_channel": "ADC Channel",
            "adc_voltage_V": "ADC Voltage [V]",
            "input_voltage_V": "Sensor Input Voltage [V]",
            "primary_name": "Primary Value Name",
            "primary_value": "Primary Value",
            "primary_unit": "Primary Unit",
            "identification_resistance_ohm": "Identification Resistance [ohm]",
            "gas": "Gas",
            "calibration_factor_C": "Gas Correction Factor C",
            "calibration_region": "Gas Correction Region",
            "rs485_address": "RS485 Address",
            "rs485_device": "RS485 Device",
            "rs485_error_code": "RS485 Error Code",
        }
        for index in (1, 2, 3):
            names[f"secondary{index}_name"] = f"Secondary {index} Name"
            names[f"secondary{index}_value"] = f"Secondary {index} Value"
            names[f"secondary{index}_unit"] = f"Secondary {index} Unit"
        return f"Channel {channel} {names.get(field, field.replace('_', ' ').title())}"

    def _standard_primary_header(self, state: ChannelState) -> str:
        channel = state.index + 1
        if state.channel_mode == ChannelMode.VACUUM_GAUGE:
            return f"Channel {channel} Pressure [{state.unit}]"
        if state.channel_mode == ChannelMode.CUSTOM_ANALOG:
            unit = f" [{state.custom_unit}]" if state.custom_unit else ""
            return f"Channel {channel} {state.custom_name}{unit}"
        meta = self.rs485_parameter_meta(state, state.pump_primary_param)
        name = str(meta.get("name", f"P{state.pump_primary_param:03d}"))
        unit = str(meta.get("unit", ""))
        return f"Channel {channel} {name}" + (f" [{unit}]" if unit else "")

    def _build_recording_schema(self) -> tuple[list[str], list[str]]:
        events = self._recording_event_columns()
        if self.recording_mode == "diagnostic":
            old = diagnostic_header(channel_count=2)
            keys = old[:2] + events + old[2:]
            return keys, [self._friendly_diagnostic_header(key) for key in keys]

        keys = ["timestamp", "elapsed_s", *events]
        headers = [
            "Timestamp",
            "Elapsed Time [s]",
            "Record Type",
            "Event Channel",
            "Event Type",
            "Event Kind",
            "Event Text",
        ]
        if self.record_include_environment:
            keys += ["pcb_temperature_C", "fan_on"]
            headers += ["PCB Temperature [°C]", "Fan On"]

        for state in self.channels:
            channel = state.index + 1
            prefix = f"ch{channel}_"
            keys += [prefix + "device", prefix + "primary_value"]
            headers += [f"Channel {channel} Device", self._standard_primary_header(state)]
            if state.channel_mode == ChannelMode.RS485_DEVICE:
                keys += [prefix + "primary_cached", prefix + "primary_age_s"]
                headers += [f"Channel {channel} Primary Cached", f"Channel {channel} Primary Age [s]"]
            if self.record_include_status:
                keys += [prefix + "status", prefix + "alarm"]
                headers += [f"Channel {channel} Status", f"Channel {channel} Alarm"]
            if self.record_include_sensor_voltage:
                keys.append(prefix + "input_voltage_V")
                headers.append(f"Channel {channel} Sensor Input Voltage [V]")
            if self.record_include_gas_calibration:
                keys += [prefix + "gas", prefix + "calibration_factor_C"]
                headers += [f"Channel {channel} Gas", f"Channel {channel} Gas Correction Factor C"]
            if self.record_include_rs485_secondary:
                for index, parameter in enumerate(state.pump_secondary_params, 1):
                    if state.channel_mode == ChannelMode.RS485_DEVICE and parameter is not None:
                        meta = self.rs485_parameter_meta(state, parameter)
                        name = str(meta.get("name", f"P{parameter:03d}"))
                        unit = str(meta.get("unit", ""))
                        keys.append(prefix + f"secondary{index}_value")
                        headers.append(
                            f"Channel {channel} {name}" + (f" [{unit}]" if unit else "")
                        )
        return keys, headers

    def _build_recording_header(self) -> list[str]:
        _keys, headers = self._build_recording_schema()
        return headers

    def _record_option(self, name):
        if self.recording and name in self.recording_options:
            return self.recording_options[name]
        return getattr(self, name)

    def _show_recording_error(self, message: str) -> None:
        # A background recording failure must not create a modal window
        # attached to the disabled main window behind Settings.
        modal = QApplication.activeModalWidget()
        QMessageBox.critical(modal if modal is not None else self, "Recording error", message)

    def _recording_failed(self, exc):
        self.recording_error = str(exc)
        logger.error("Recording stopped: %s", exc)
        self.stop_recording()
        message = f"Recording stopped because data could not be saved:\n{exc}"
        QTimer.singleShot(0, lambda: self._show_recording_error(message))

    def _standard_channel_record(self, state: ChannelState) -> dict[str,Any]:
        prefix=f"ch{state.index+1}_"; device=state.sensor.name if state.channel_mode==ChannelMode.VACUUM_GAUGE else (state.custom_name if state.channel_mode==ChannelMode.CUSTOM_ANALOG else state.rs485_device_name)
        value=state.current_value
        if state.status != MeasurementStatus.OK or (isinstance(value,float) and not math.isfinite(value)):value=""
        result={prefix+"mode":state.channel_mode,prefix+"device":device,prefix+"primary_name":state.current_name,prefix+"primary_value":value if isinstance(value,(str,int,float)) else "",prefix+"primary_unit":state.current_unit}
        if state.channel_mode == ChannelMode.RS485_DEVICE:
            result[prefix + "primary_cached"] = int(state.primary_cached)
            age = state.rs485_value_age(state.pump_primary_param)
            result[prefix + "primary_age_s"] = f"{age:.3f}" if math.isfinite(age) else ""
        if self._record_option("record_include_status"):result[prefix+"status"]=state.status;result[prefix+"alarm"]=state.active_alarm_kind or ""
        if self._record_option("record_include_sensor_voltage"):result[prefix+"input_voltage_V"]=f"{state.sensor_voltage:.8f}" if math.isfinite(state.sensor_voltage) else ""
        if self._record_option("record_include_gas_calibration"):result[prefix+"gas"]=state.gas if state.channel_mode==ChannelMode.VACUUM_GAUGE else "";result[prefix+"calibration_factor_C"]=f"{state.factor:.8g}" if state.channel_mode==ChannelMode.VACUUM_GAUGE else ""
        if self._record_option("record_include_rs485_secondary") and state.channel_mode==ChannelMode.RS485_DEVICE:
            for i,param in enumerate(state.pump_secondary_params,1):
                if param is None:continue
                meta=self.rs485_parameter_meta(state,param);result[prefix+f"secondary{i}_name"]=meta.get("name",f"P{param:03d}");result[prefix+f"secondary{i}_value"]=state.pump_values.get(param,"") if state.rs485_value_fresh(param) else "";result[prefix+f"secondary{i}_unit"]=meta.get("unit","")
        return result


    def _write_record_dict(self, values: dict[str, Any]) -> None:
        if (
            not self.recording
            or self.csv_writer is None
            or not self.recording_keys
        ):
            return
        try:
            self.csv_writer.writerow([values.get(key, "") for key in self.recording_keys])
            if self.csv_file is not None:
                self.csv_file.flush()
        except (OSError, ValueError, csv.Error) as exc:
            self._recording_failed(exc)

    def _write_event_record(self, channel_index: int, event) -> None:
        values={"timestamp":datetime.now().isoformat(timespec="milliseconds"),"elapsed_s":f"{time.monotonic()-self.record_start:.3f}","record_type":"EVENT","event_channel":channel_index+1,"event_type":event.event_type,"event_kind":event.kind,"event_text":event.text}
        if self._record_option("recording_mode")=="diagnostic" or self._record_option("record_include_environment"):values["pcb_temperature_C"]=f"{self.current_temperature_c:.3f}" if self.current_temperature_c is not None else "";values["fan_on"]=int(self.fan_output.state)
        self._write_record_dict(values)

    def _write_measurement_record(self, diagnostic_rows: list[list[Any]]) -> None:
        elapsed=time.monotonic()-self.record_start; timestamp=datetime.now().isoformat(timespec="milliseconds")
        if self._record_option("recording_mode")=="diagnostic":
            old_header=diagnostic_header(channel_count=2); old_values=[timestamp,f"{elapsed:.3f}",f"{self.current_temperature_c:.3f}" if self.current_temperature_c is not None else "",int(self.fan_output.state)]
            for row in diagnostic_rows:old_values.extend(row)
            values=dict(zip(old_header,old_values));values.update({"record_type":"MEASUREMENT","event_channel":"","event_type":"","event_kind":"","event_text":""});self._write_record_dict(values);return
        values={"timestamp":timestamp,"elapsed_s":f"{elapsed:.3f}","record_type":"MEASUREMENT","event_channel":"","event_type":"","event_kind":"","event_text":""}
        if self._record_option("record_include_environment"):values["pcb_temperature_C"]=f"{self.current_temperature_c:.3f}" if self.current_temperature_c is not None else "";values["fan_on"]=int(self.fan_output.state)
        for state in self.channels:values.update(self._standard_channel_record(state))
        self._write_record_dict(values)
    def _cancel_rs485_work(self):
        self._rs485_scan_cancel.set()
        for name in ("_rs485_scan_future", "_rs485_poll_future", "_rs485_command_future"):
            future = getattr(self, name, None)
            if future is not None:
                future.cancel()
            setattr(self, name, None)
        self.channels[1].rs485_scanning = False
        self._rs485_release_future = self.rs485_worker.submit(self.rs485_port.close)

    def configure_channel_interfaces(self, old_modes: list[str], startup: bool=False) -> None:
        ch2 = self.channels[1]
        signature = (ch2.channel_mode, ch2.rs485_protocol, ch2.rs485_address_mode, ch2.rs485_manual_address,
                     ch2.pump_primary_param, tuple(ch2.pump_secondary_params), ch2.pump_alarm_parameter)
        if (not startup and old_modes[1] == ch2.channel_mode
                and signature == getattr(self, "_rs485_interface_signature", None)):
            return
        self._rs485_interface_signature = signature
        self._cancel_rs485_work()
        profile = self.rs485_profile(ch2)
        if profile:
            ch2.rs485_profile_key = profile.key
            self.normalize_rs485_dashboard_selection(ch2, profile)
        ch2.rs485_connected = False
        ch2.pump_values.clear()
        ch2.pump_value_times.clear()
        ch2.pump_value_failures.clear()
        if ch2.channel_mode == ChannelMode.RS485_DEVICE:
            self.serial_ports[1].close()
            self.request_rs485_scan(1, force=not startup)
        else:
            ch2.connection_status = ConnectionStatus.NOT_APPLICABLE

    def request_rs485_scan(self, channel_index=1, force=False,
                           address_mode=None, manual_address=None):
        if channel_index != 1 or self._closing:
            return
        state = self.channels[1]
        if state.channel_mode != ChannelMode.RS485_DEVICE:
            return
        if state.rs485_scanning and not force:
            return
        self._cancel_rs485_work()
        if address_mode is not None:
            state.rs485_address_mode = address_mode
        if manual_address is not None:
            state.rs485_manual_address = manual_address
        state.rs485_connected = False
        state.rs485_consecutive_failures = 0
        state.rs485_last_success_time = 0.0
        state.pump_values.clear()
        state.pump_value_times.clear()
        state.pump_error_code = ""
        state.pump_value_failures.clear()
        state.rs485_scanning = True
        state.connection_status = ConnectionStatus.SEARCHING
        state.rs485_scan_status = "Scanning RS485 addresses…"
        self.serial_ports[1].close()
        cancel = self._rs485_scan_cancel = threading.Event()
        mode, manual, preferred = state.rs485_address_mode, state.rs485_manual_address, state.rs485_address
        driver = self.edwards_port if state.rs485_protocol == EDWARDS_PROTOCOL else self.rs485_port

        def scan():
            if cancel.is_set():
                return None, "Cancelled"
            if mode == "manual":
                ok, name = driver.probe(manual)
                return (manual if ok else None), name
            return driver.scan(preferred=preferred, cancel=cancel)

        self._rs485_scan_future = self.rs485_worker.submit(scan)

    def _finish_rs485_scan(self, state):
        future = self._rs485_scan_future
        if future is None or not future.done():
            return
        self._rs485_scan_future = None
        state.rs485_scanning = False
        try:
            address, name = future.result()
        except Exception as exc:
            address, name = None, str(exc)
        state.rs485_address = address
        state.rs485_connected = address is not None
        if address is not None:
            state.rs485_consecutive_failures = 0
            state.rs485_last_success_time = time.monotonic()
            state.rs485_device_name = name
            profile = self.rs485_profile_for(name)
            state.rs485_profile_key = profile.key if profile else ""
            if profile:
                self.normalize_rs485_dashboard_selection(state, profile)
            state.connection_status = ConnectionStatus.CONNECTED
            state.rs485_scan_status = "Connected"
            state.rs485_next_scan_time = 0.0
        else:
            state.connection_status = ConnectionStatus.DISCONNECTED
            state.rs485_scan_status = f"No RS485 device: {name}"
            state.rs485_next_scan_time = time.monotonic() + 5.0 if state.rs485_address_mode == "auto" else 0.0
        state.rs485_needs_refresh = True

    def _submit_rs485_poll(self, state):
        profile = self.rs485_profile(state)
        selected = [
            *state.pump_secondary_params,
            state.pump_alarm_parameter,
            self.rs485_error_parameter(state),
        ]
        selected = [p for p in selected if p is not None]
        address = state.rs485_address
        cancel = self._rs485_scan_cancel
        edwards = state.rs485_protocol == EDWARDS_PROTOCOL

        if edwards:
            # Edwards objects often return several dashboard values in one reply
            # (e.g. V809 contains voltage, current and power). Round-robin by
            # object instead of by synthetic UI parameter so one object is not
            # queried repeatedly merely because several cards use its fields.
            params = [state.pump_primary_param]
            already = {"V802", edwards_parameter_query(state.pump_primary_param)}
            groups: list[tuple[str, int]] = []
            seen: set[str] = set()
            for parameter in selected:
                query = edwards_parameter_query(parameter)
                if not query or query in already or query in seen:
                    continue
                seen.add(query)
                groups.append((query, parameter))
            if groups:
                _, representative = groups[state.pump_poll_index % len(groups)]
                params.append(representative)
                state.pump_poll_index += 1
            requests = []
        else:
            status_parameters = list(profile.control_status_parameters) if profile else []
            params = list(dict.fromkeys([state.pump_primary_param, *status_parameters]))
            extras = list(dict.fromkeys(
                p for p in selected if p not in params
            ))
            if extras:
                params.append(extras[state.pump_poll_index % len(extras)])
                state.pump_poll_index += 1
            requests = [
                (p, int(self.rs485_parameter_meta(state, p).get("data_type", 1)))
                for p in params
            ]

        def poll():
            if cancel.is_set():
                return []
            if edwards:
                return self.edwards_port.read_parameters(address, params)
            results = []
            for parameter, data_type in requests:
                if cancel.is_set():
                    break
                ok, value = self.rs485_port.read_parameter(
                    address, parameter, data_type
                )
                results.append((parameter, ok, value, time.monotonic()))
            return results

        self._rs485_poll_future = self.rs485_worker.submit(poll)


    def _record_rs485_command(
        self, state: ChannelState, command: str, value: Any, result: str
    ) -> None:
        logger.info(
            "%s CH%d %s %s: %s",
            "Edwards" if state.rs485_protocol == EDWARDS_PROTOCOL else "Pfeiffer",
            state.index + 1, command, value, result,
        )
        if self.recording:
            self._write_record_dict({
                "timestamp": datetime.now().isoformat(timespec="milliseconds"),
                "elapsed_s": f"{time.monotonic() - self.record_start:.3f}",
                "record_type": "COMMAND",
                "event_channel": state.index + 1,
                "event_type": "RS485_COMMAND",
                "event_kind": command,
                "event_text": f"{command} {value}: {result}",
            })

    def _queue_rs485_command(
        self, state: ChannelState, description: str, command: str, value: Any, operation
    ) -> None:
        if self._rs485_command_future is not None:
            if not self._rs485_command_future.done():
                QMessageBox.information(
                    self, "RS485 command", "Another pump command is still being processed."
                )
                return
            self._finish_rs485_command()
        state.rs485_scan_status = f"Sending: {description}…"
        self._rs485_command_context = {
            "state": state, "description": description, "command": command, "value": value
        }
        cancel = self._rs485_scan_cancel
        signature = (state.channel_mode, state.rs485_protocol, state.rs485_address)
        def guarded_operation():
            if (cancel.is_set() or self._closing or not state.rs485_connected
                    or signature != (state.channel_mode, state.rs485_protocol, state.rs485_address)):
                raise RuntimeError("Connection changed before command was sent")
            return operation()
        self._rs485_command_future = self.rs485_worker.submit(guarded_operation)

    def _finish_rs485_command(self) -> None:
        future = self._rs485_command_future
        if future is None or not future.done():
            return
        context = self._rs485_command_context or {}
        self._rs485_command_future = None
        self._rs485_command_context = None
        state = context.get("state")
        try:
            result = str(future.result())
            if state is not None:
                state.rs485_scan_status = "Connected · command applied"
                # Let the next polling cycle confirm the real state instead of
                # optimistically changing dashboard values.
                state.pump_value_times.clear()
                self._record_rs485_command(
                    state, str(context.get("command", "command")),
                    context.get("value", ""), result,
                )
        except Exception as exc:
            if future.cancelled():
                if state is not None:
                    self._record_rs485_command(state, str(context.get("command", "command")), context.get("value", ""), "Cancelled before sending")
                return
            message = str(exc)
            if state is not None:
                state.rs485_scan_status = f"Command not confirmed: {message}"
                self._record_rs485_command(
                    state, str(context.get("command", "command")),
                    context.get("value", ""), message,
                )
            QMessageBox.warning(
                self,
                "Pump command not confirmed",
                "The command was not confirmed by the device. The physical pump state may be unknown.\n\n" + message,
            )

    def _require_rs485_control_state(self, channel_index: int) -> ChannelState | None:
        if channel_index != 1:
            return None
        state = self.channels[channel_index]
        if (
            state.channel_mode != ChannelMode.RS485_DEVICE
            or not state.rs485_connected
            or state.rs485_address is None
        ):
            QMessageBox.information(self, "Pump control", "Connect the RS485 device first.")
            return None
        return state

    def edit_rs485_parameter(self, channel_index: int, parameter: int) -> None:
        state = self._require_rs485_control_state(channel_index)
        if state is None:
            return
        meta = self.rs485_parameter_meta(state, parameter)
        control = dict(meta.get("control") or {})
        if not control:
            return
        if state.rs485_protocol != EDWARDS_PROTOCOL and int(parameter) == 10:
            self.toggle_rs485_pump(channel_index)
            return
        kind = str(control.get("kind", ""))
        name = str(meta.get("name", f"P{parameter:03d}"))
        unit = str(meta.get("unit", ""))
        current = state.pump_values.get(parameter)
        value: Any
        command_name: str

        if kind == "number":
            minimum = float(control.get("min", -1e9))
            maximum = float(control.get("max", 1e9))
            decimals = int(control.get("decimals", meta.get("decimals", 0)))
            initial = float(current) if isinstance(current, (int, float)) else minimum
            value, ok = QInputDialog.getDouble(
                self, f"Set {name}",
                f"New {name}" + (f" ({unit})" if unit else "") + ":",
                initial, minimum, maximum, decimals,
            )
            if not ok:
                return
            if decimals == 0:
                value = int(round(value))
            if state.rs485_protocol == EDWARDS_PROTOCOL and control.get("persistent_choice"):
                box = QMessageBox(self)
                box.setWindowTitle(f"Apply {name}")
                box.setText(
                    f"Set {name} to {value:g} {unit}?\n\n"
                    "Temporary changes use Edwards volatile memory and are lost after power cycling. "
                    "Persistent changes are stored in non-volatile memory. This is the standby-speed target; "
                    "the pump follows it only while Standby is selected."
                )
                temporary = box.addButton("Apply temporarily", QMessageBox.ButtonRole.AcceptRole)
                persistent = box.addButton("Store persistently", QMessageBox.ButtonRole.ActionRole)
                cancel = box.addButton(QMessageBox.StandardButton.Cancel)
                box.setDefaultButton(temporary)
                box.exec()
                clicked = box.clickedButton()
                if clicked == cancel:
                    return
                command_name = str(
                    control.get("persistent_write_object")
                    if clicked == persistent
                    else control.get("write_object")
                )
            else:
                if state.rs485_protocol != EDWARDS_PROTOCOL and int(parameter) == 707:
                    box = QMessageBox(self)
                    box.setWindowTitle("Set rotation speed")
                    box.setText(
                        f"Set rotation-speed setpoint to {value:g} {unit}?\n\n"
                        "Pfeiffer parameter P707 defines the setpoint. The pump follows this setpoint only when "
                        "rotation-speed setting mode P026 is enabled."
                    )
                    activate = box.addButton("Set and activate", QMessageBox.ButtonRole.AcceptRole)
                    set_only = box.addButton("Set only", QMessageBox.ButtonRole.ActionRole)
                    cancel = box.addButton(QMessageBox.StandardButton.Cancel)
                    box.setDefaultButton(activate)
                    box.exec()
                    clicked = box.clickedButton()
                    if clicked == cancel:
                        return
                    control["activate_speed_mode"] = clicked == activate
                else:
                    if QMessageBox.question(
                        self, "Confirm pump setting",
                        f"Set {name} to {value:g}" + (f" {unit}" if unit else "") + "?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                        QMessageBox.StandardButton.Cancel,
                    ) != QMessageBox.StandardButton.Yes:
                        return
                command_name = str(control.get("write_object", parameter))

        elif kind == "toggle":
            current_on = bool(current)
            value = 0 if current_on else 1
            target = "OFF" if current_on else "ON"
            if QMessageBox.question(
                self, "Confirm pump setting", f"Set {name} to {target}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            ) != QMessageBox.StandardButton.Yes:
                return
            command_name = str(control.get("write_object", parameter))

        elif kind == "enum":
            options = {str(k): str(v) for k, v in control.get("options", {}).items()}
            keys = list(options)
            labels = [options[k] for k in keys]
            try:
                current_key = str(int(current))
                current_index = max(0, keys.index(current_key))
            except Exception:
                current_index = 0
            label, ok = QInputDialog.getItem(
                self, f"Set {name}", f"New {name}:", labels, current_index, False
            )
            if not ok:
                return
            key = keys[labels.index(label)]
            value = int(key)
            if QMessageBox.question(
                self, "Confirm pump setting", f"Set {name} to {label}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            ) != QMessageBox.StandardButton.Yes:
                return
            command_name = str(control.get("write_object", parameter))
        else:
            return

        address = int(state.rs485_address)
        if state.rs485_protocol == EDWARDS_PROTOCOL:
            def operation():
                return self.edwards_port.write(address, command_name, int(value))
        else:
            data_type = int(control.get("data_type", meta.get("data_type", 1)))
            if control.get("activate_speed_mode") and int(parameter) == 707:
                def operation():
                    self.rs485_port.write_parameter(address, 707, data_type, value)
                    return self.rs485_port.write_parameter(address, 26, 7, 1)
            else:
                def operation():
                    return self.rs485_port.write_parameter(
                        address, int(parameter), data_type, value
                    )
        self._queue_rs485_command(
            state, f"{name} = {value}", command_name, value, operation
        )

    def toggle_rs485_pump(self, channel_index: int) -> None:
        state = self._require_rs485_control_state(channel_index)
        if state is None:
            return
        address = int(state.rs485_address)
        if state.rs485_protocol == EDWARDS_PROTOCOL:
            status1 = int(state.pump_values.get(829, 0) or 0)
            running = bool(status1 & (1 << 1)) or float(state.pump_values.get(802, 0) or 0) > 0
            target = 0 if running else 1
            action = "STOP" if running else "START"
            note = (
                "Edwards requires a pump started in serial control mode to be stopped through serial control. "
                "Verify Serial Enable/REMOTE wiring before starting."
            )
            if QMessageBox.question(
                self, f"{action} pump?", f"Send {action} to {state.rs485_device_name}?\n\n{note}",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            ) != QMessageBox.StandardButton.Yes:
                return
            def operation():
                return self.edwards_port.write(address, "C802", target)
            self._queue_rs485_command(state, action.title(), "C802", target, operation)
            return

        running = bool(state.pump_values.get(10, False))
        action = "STOP" if running else "START"
        body = (
            f"Send {action} to {state.rs485_device_name}?"
            + ("" if running else "\n\nStarting sets Motor pump [P:023] = ON and then Pumping station [P:010] = ON, as specified by Pfeiffer.")
        )
        if QMessageBox.question(
            self, f"{action} pump?", body,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Yes:
            return
        if running:
            def operation():
                return self.rs485_port.write_parameter(address, 10, 0, False)
            command = "P010"; value = 0
        else:
            def operation():
                self.rs485_port.write_parameter(address, 23, 0, True)
                return self.rs485_port.write_parameter(address, 10, 0, True)
            command = "P023+P010"; value = 1
        self._queue_rs485_command(state, action.title(), command, value, operation)

    def toggle_rs485_standby(self, channel_index: int) -> None:
        state = self._require_rs485_control_state(channel_index)
        if state is None:
            return
        address = int(state.rs485_address)
        if state.rs485_protocol == EDWARDS_PROTOCOL:
            status1 = int(state.pump_values.get(829, 0) or 0)
            active = bool(status1 & (1 << 2))
            value = 0 if active else 1
            label = "Full speed" if active else "Standby"
            if QMessageBox.question(
                self, "Change pump speed mode", f"Switch Edwards pump to {label}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            ) != QMessageBox.StandardButton.Yes:
                return
            def operation():
                return self.edwards_port.write(address, "C803", value)
            self._queue_rs485_command(state, label, "C803", value, operation)
        else:
            active = bool(state.pump_values.get(2, False))
            value = not active
            label = "Full speed" if active else "Standby"
            if QMessageBox.question(
                self, "Change pump speed mode", f"Switch Pfeiffer pump to {label}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            ) != QMessageBox.StandardButton.Yes:
                return
            def operation():
                return self.rs485_port.write_parameter(address, 2, 0, value)
            self._queue_rs485_command(state, label, "P002", int(value), operation)

    def acknowledge_rs485_error(self, channel_index: int) -> None:
        state = self._require_rs485_control_state(channel_index)
        if state is None or state.rs485_protocol == EDWARDS_PROTOCOL:
            return
        if QMessageBox.question(
            self, "Acknowledge pump error?",
            "Send Pfeiffer error acknowledgement [P:009]? This does not remove the underlying cause of a fault.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) != QMessageBox.StandardButton.Yes:
            return
        address = int(state.rs485_address)
        def operation():
            return self.rs485_port.write_parameter(address, 9, 0, True)
        self._queue_rs485_command(state, "Error acknowledgement", "P009", 1, operation)

    def rs485_error_text(self, state: ChannelState) -> str:
        if state.rs485_protocol == EDWARDS_PROTOCOL:
            return edwards_fault_text(state.pump_values.get(827))
        code = str(state.pump_values.get(303, "")).strip()
        return code or "Unknown error"

    def _evaluate_alarm(self, state: ChannelState) -> None:
        state.active_alarm_kind = None
        state.active_alarm_text = ""

        # Reaching this method means the measured quantity itself is valid.
        # Even a disabled alarm is therefore an evaluated "no alarm" state.
        state.alarm_condition_evaluated = True

        if not state.alarm_enabled:
            return

        if state.channel_mode == ChannelMode.VACUUM_GAUGE:
            value = state.sensor.to_mbar(
                state.corrected,
                state.unit,
            )
            lower = state.lower_alarm_mbar
            upper = state.upper_alarm_mbar
            label = "PRESSURE"

        elif state.channel_mode == ChannelMode.CUSTOM_ANALOG:
            value = float(state.current_value)
            lower = state.custom_alarm_lower
            upper = state.custom_alarm_upper
            label = state.custom_name.upper()

        else:
            fault_parameter = self.rs485_error_parameter(state)
            if state.pump_alarm_on_error and not state.rs485_value_fresh(fault_parameter):
                state.active_alarm_kind = AlarmKind.ERROR
                state.active_alarm_text = "PUMP FAULT STATUS STALE / UNAVAILABLE"
                return
            if (
                state.pump_alarm_on_error
                and self._pump_error_active(
                    state.pump_error_code
                )
            ):
                state.active_alarm_kind = AlarmKind.ERROR
                state.active_alarm_text = (
                    f"{'EDWARDS' if state.rs485_protocol == EDWARDS_PROTOCOL else 'PFEIFFER'} ERROR · "
                    f"{self.rs485_error_text(state)}"
                )
                return

            value = state.pump_values.get(
                state.pump_alarm_parameter
            )

            # The requested alarm parameter has not been obtained yet. Do not
            # interpret "unknown" as a cleared alarm condition.
            if (not state.rs485_value_fresh(state.pump_alarm_parameter)
                    or not isinstance(value, (int, float)) or not math.isfinite(value)):
                if state.alarm_on_measurement_error:
                    state.active_alarm_kind = AlarmKind.ERROR
                    state.active_alarm_text = "ALARM PARAMETER STALE / UNAVAILABLE"
                else:
                    state.alarm_condition_evaluated = False
                return

            lower = state.pump_alarm_lower
            upper = state.pump_alarm_upper
            label = str(
                self.rs485_parameter_meta(
                    state,
                    state.pump_alarm_parameter,
                ).get("name", "PUMP")
            ).upper()

        condition = state.alarm_runtime.condition
        previous_kind = condition.kind if condition is not None else None
        alarm_kind = limit_alarm_kind(
            value, lower, upper,
            state.lower_alarm_enabled, state.upper_alarm_enabled,
            previous_kind, state.alarm_hysteresis_percent,
        )
        if alarm_kind is not None:
            state.active_alarm_kind = alarm_kind
            state.active_alarm_text = f"{alarm_kind.upper()} {label} ALARM"

    @staticmethod
    def _pump_error_active(code: str) -> bool:
        normalized=str(code).strip().upper().replace(" ","")
        return bool(normalized and normalized not in {"0","000000","ERR000","NO_ERROR","NOERROR","---"})

    def _append_graph(self, state: ChannelState) -> None:
        if not isinstance(state.current_value,(int,float)) or not math.isfinite(float(state.current_value)): return
        elapsed = state.graph_elapsed()
        state.times.append(elapsed)
        state.pressures.append(float(state.current_value))

    def _append_graph_gap(self, state: ChannelState) -> None:
        """Break the plotted curve while the current measurement is invalid."""
        if state.pressures and math.isnan(state.pressures[-1]):
            return
        state.times.append(state.graph_elapsed())
        state.pressures.append(float("nan"))

    def _update_vacuum(
        self,
        state: ChannelState,
        panel: ChannelPanel,
        serial_port: SerialGaugePort,
    ) -> None:
        serial_frame = None
        release = getattr(self, "_rs485_release_future", None)
        if state.index == 1 and release is not None and not release.done():
            state.status = MeasurementStatus.INITIALIZING
            panel.show_message("WAITING FOR SERIAL INTERFACE")
            return

        if state.auto_detect:
            state.ident_voltage = self.source.read_adc_voltage(
                state.ident_adc_channel
            )

            # Serial data can resolve gauges that share an ID resistor.
            serial_frame = serial_port.poll(state.sensor.name)
            serial_sensor_type = (
                serial_frame.get("sensor_type")
                if serial_frame
                else None
            )
            detection = self.identifier.detect(
                state.ident_voltage,
                serial_sensor_type=serial_sensor_type,
            )

            state.ident_resistance_ohm = detection[
                "resistance_ohm"
            ]
            state.detection_status = detection["status"]
            state.detection_label = detection["label"]
            state.detection_candidates = detection["candidates"]
            state.detected_profile_name = detection.get("profile")

            detected_name = detection.get("profile")

            if detected_name in self.sensor_profiles:
                new_sensor = self.sensor_profiles[detected_name]

                if new_sensor.name != state.sensor.name:
                    old_unit = state.unit
                    old_gas = state.gas
                    state.sensor = new_sensor
                    state.unit = (
                        old_unit
                        if old_unit in new_sensor.units
                        else new_sensor.units[0]
                    )
                    state.gas = (
                        old_gas
                        if old_gas in new_sensor.gases
                        else new_sensor.gases[0]
                    )
                    panel.refresh_configuration()

            elif detection["status"] == "AMBIGUOUS":
                state.status = MeasurementStatus.AMBIGUOUS_GAUGE_ID
                state.connection_status = ConnectionStatus.DISCONNECTED
                panel.show_detection_problem(
                    f"AMBIGUOUS GAUGE ID\n{detection['label']}",
                    state.ident_resistance_ohm,
                )
                return

            elif detection["status"] in {
                "UNKNOWN",
                "OPEN",
                "NO_GAUGE",
            }:
                state.status = MeasurementStatus.GAUGE_ID_NOT_FOUND
                state.connection_status = ConnectionStatus.DISCONNECTED
                panel.show_detection_problem(
                    detection["label"],
                    state.ident_resistance_ohm,
                )
                return

        else:
            state.detection_status = "MANUAL"
            state.detection_label = "Manual selection"
            state.detected_profile_name = None

        if state.measurement_source == "rs232":
            if not state.sensor.supports_rs232:
                state.status = MeasurementStatus.RS232_NOT_SUPPORTED
                state.connection_status = ConnectionStatus.ERROR
                panel.show_detection_problem(
                    "RS232 NOT SUPPORTED",
                    state.ident_resistance_ohm,
                )
                return

            serial_frame = (
                serial_frame
                or serial_port.poll(state.sensor.name)
            )

            if serial_frame is None:
                state.status = MeasurementStatus.RS232_NO_DATA
                state.connection_status = ConnectionStatus.DISCONNECTED
                state.serial_error = serial_port.last_error
                panel.show_message(
                    "RS232: NO VALID DATA",
                    state.serial_error,
                )
                return

            state.connection_status = ConnectionStatus.CONNECTED
            serial_name = serial_frame["sensor_name"]

            if (
                state.auto_detect
                and serial_name in self.sensor_profiles
            ):
                state.sensor = self.sensor_profiles[serial_name]

            state.adc_voltage = float("nan")
            state.raw_sensor_voltage = float("nan")
            state.analog_voltage_filter.reset()
            state.sensor_voltage = float("nan")
            indicated_mbar = serial_frame["pressure_mbar"]
            state.indicated = state.sensor.from_mbar(
                indicated_mbar,
                state.unit,
            )
            state.serial_info = {
                **serial_frame,
                "connected": True,
                "command_response": dict(
                    serial_port.command_response
                ),
            }

            if serial_frame.get("errors"):
                state.status = MeasurementStatus.ERROR
                state.serial_error = "; ".join(serial_frame["errors"])
                panel.show_message("SENSOR ERROR", state.serial_error)
                return
            state.serial_error = "; ".join(serial_frame.get("warnings", []))

            # The byte-2 status bits are more authoritative than a sent command.
            # Verification is completed in update_measurements() after polling,
            # only when a fresh, valid RS232 frame actually arrived.

        else:
            state.connection_status = ConnectionStatus.NOT_APPLICABLE
            state.adc_voltage = self.source.read_adc_voltage(
                state.adc_channel
            )
            state.raw_sensor_voltage = (
                state.adc_voltage * self.divider_multiplier
            )
            if not -0.05 <= state.raw_sensor_voltage <= 10.05:
                raise ValueError(f"Raw analog input outside 0–10 V: {state.raw_sensor_voltage:.4f} V")
            state.filtered_sensor_voltage = state.analog_voltage_filter.update(
                state.raw_sensor_voltage, time.monotonic(), state.analog_filter_seconds
            )
            state.sensor_voltage = state.calibrated_analog_voltage(
                state.filtered_sensor_voltage
            )

            now = time.monotonic()

            if state.sensor_voltage <= self.no_gauge_threshold:
                if state.zero_since is None:
                    state.zero_since = now

                if now - state.zero_since >= self.no_gauge_delay:
                    state.status = MeasurementStatus.NO_GAUGE
                    panel.show_no_gauge()
                    return
            else:
                state.zero_since = None

            state.indicated = state.sensor.indicated_pressure(
                state.sensor_voltage,
                state.unit,
            )

        (
            state.factor,
            state.region,
            state.factor_defined,
        ) = state.sensor.calibration(
            state.indicated,
            state.unit,
            state.gas,
        )
        state.corrected = state.indicated * state.factor

        if not all(
            math.isfinite(value)
            for value in (
                state.indicated,
                state.corrected,
            )
        ):
            raise ValueError(
                "Sensor conversion produced a non-finite value."
            )

        in_range = (
            state.sensor.pressure_is_in_range(
                state.indicated,
                state.unit,
            )
            and state.sensor.pressure_is_in_range(
                state.corrected,
                state.unit,
            )
        )

        if state.measurement_source == "analog":
            in_range = (
                in_range
                and state.sensor.voltage_is_in_range(
                    state.sensor_voltage
                )
            )

        if not in_range:
            state.status = MeasurementStatus.OUTSIDE_SENSOR_RANGE
            panel.show_out_of_range()
            return

        state.current_name = "Pressure"
        state.current_unit = state.unit
        state.current_value = state.corrected
        state.status = MeasurementStatus.OK
        state.last_valid = True

        self._evaluate_alarm(state)
        self._append_graph(state)
        panel.show_valid()

    def _update_custom(
        self,
        state: ChannelState,
        panel: ChannelPanel,
    ) -> None:
        state.connection_status = ConnectionStatus.NOT_APPLICABLE
        state.adc_voltage = self.source.read_adc_voltage(
            state.adc_channel
        )
        state.raw_sensor_voltage = (
            state.adc_voltage * self.divider_multiplier
        )
        if not -0.05 <= state.raw_sensor_voltage <= 10.05:
            state.status = MeasurementStatus.CUSTOM_INPUT_RANGE
            panel.show_message("RAW INPUT OUTSIDE 0–10 V", f"Uncalibrated input: {state.raw_sensor_voltage:.4f} V")
            return
        state.filtered_sensor_voltage = state.analog_voltage_filter.update(
            state.raw_sensor_voltage, time.monotonic(), state.analog_filter_seconds
        )
        state.sensor_voltage = state.calibrated_analog_voltage(
            state.filtered_sensor_voltage
        )

        if (
            state.sensor_voltage < -0.05
            or state.sensor_voltage > 10.05
        ):
            state.status = MeasurementStatus.CUSTOM_INPUT_RANGE
            state.current_value = float("nan")
            panel.show_message(
                "INPUT OUTSIDE 0–10 V",
                f"Measured sensor input: "
                f"{state.sensor_voltage:.3f} V",
            )
            return

        value = state.custom_convert(
            state.sensor_voltage
        )

        if not math.isfinite(value):
            raise ValueError(
                "Custom sensor conversion produced "
                "a non-finite value."
            )

        state.current_name = state.custom_name
        state.current_unit = state.custom_unit
        state.current_value = value
        state.corrected = value
        state.status = MeasurementStatus.OK

        self._evaluate_alarm(state)
        self._append_graph(state)
        panel.show_valid()

    def _show_cached_rs485_primary(
        self,
        state: ChannelState,
        panel: ChannelPanel,
    ) -> bool:
        """Render the last valid RS485 primary value without declaring a data gap.

        The current Edwards hardware path can lose the first bytes of an occasional
        reply around half-duplex TX/RX turnaround. A poll that is
        still running, or one transiently missed poll, must therefore not blank a
        value that was valid only moments earlier.
        """
        primary = state.pump_values.get(state.pump_primary_param)
        if not isinstance(primary, (int, float)) or not math.isfinite(primary):
            return False
        meta = self.rs485_parameter_meta(state, state.pump_primary_param)
        state.current_name = str(meta.get("name", f"P{state.pump_primary_param:03d}"))
        state.current_unit = str(meta.get("unit", ""))
        state.current_value = float(primary)
        state.corrected = float(primary)
        state.primary_cached = not state.rs485_value_fresh(state.pump_primary_param)
        state.status = MeasurementStatus.CACHED if state.primary_cached else MeasurementStatus.OK
        self._evaluate_alarm(state)
        if not state.primary_cached:
            self._append_graph(state)
        panel.show_valid()
        return True

    def _update_rs485_device(
        self,
        state: ChannelState,
        panel: ChannelPanel,
    ) -> None:
        state.adc_voltage = float("nan")
        state.raw_sensor_voltage = float("nan")
        state.sensor_voltage = float("nan")
        self._finish_rs485_scan(state)
        edwards = state.rs485_protocol == EDWARDS_PROTOCOL
        normal_max_age = max(2.0, float(self.config.get("sample_interval_ms", 250)) / 1000 * 8)
        # Keep the last good primary value long enough to bridge short scheduler/
        # poll gaps for every RS485 device. A real disconnect is handled by the
        # consecutive-failure counter below and clears the cache explicitly.
        # This prevents a healthy TC600 from briefly flashing WAITING FOR DATA
        # merely because a fresh poll has not completed before the UI refresh.
        max_age = max(normal_max_age, 20.0)
        for parameter in list(state.pump_values):
            if time.monotonic() - state.pump_value_times.get(parameter, 0.0) > max_age:
                state.pump_values.pop(parameter, None)
                state.pump_value_times.pop(parameter, None)
        state.pump_error_code = str(state.pump_values.get(self.rs485_error_parameter(state), ""))

        if state.rs485_needs_refresh:
            state.rs485_needs_refresh = False
            panel.refresh_configuration()

        if not state.rs485_connected or state.rs485_address is None:
            now = time.monotonic()
            state.connection_status = (
                ConnectionStatus.SEARCHING
                if state.rs485_address_mode == "auto"
                else ConnectionStatus.DISCONNECTED
            )

            if state.rs485_address_mode == "auto":
                if not state.rs485_scanning:
                    if state.rs485_next_scan_time <= now:
                        self.request_rs485_scan(state.index)
                    elif state.rs485_next_scan_time > 0:
                        remaining = max(1, int(math.ceil(state.rs485_next_scan_time - now)))
                        if state.rs485_scan_status.startswith("RS485 error:"):
                            prefix = state.rs485_scan_status.split(" · retrying in", 1)[0]
                            state.rs485_scan_status = f"{prefix} · retrying in {remaining} s"
                        else:
                            state.rs485_scan_status = (
                                "No supported RS485 device found · "
                                f"retrying in {remaining} s"
                            )

                state.status = MeasurementStatus.RS485_SCANNING
                panel.show_message("RS485: SEARCHING", state.rs485_scan_status)
                return

            state.status = MeasurementStatus.RS485_NOT_CONNECTED
            panel.show_message("RS485: NOT CONNECTED", state.rs485_scan_status)
            return

        state.connection_status = ConnectionStatus.CONNECTED
        profile = self.rs485_profile(state)

        if profile is None:
            state.status = MeasurementStatus.RS485_NO_PROFILE
            panel.show_message("RS485 PROFILE MISSING", state.rs485_device_name)
            return

        if self._rs485_poll_future is None:
            self._submit_rs485_poll(state)
        if not self._rs485_poll_future.done():
            if self._show_cached_rs485_primary(state, panel):
                return
            state.status = MeasurementStatus.RS485_WAITING_DATA
            panel.show_message("RS485: WAITING FOR DATA")
            return

        future = self._rs485_poll_future
        self._rs485_poll_future = None
        try:
            results = future.result()
        except Exception as exc:
            results = [(state.pump_primary_param, False, str(exc), time.monotonic())]

        normalized_results = []
        for parameter, ok, value, timestamp in results:
            if time.monotonic() - timestamp > max_age:
                ok, value = False, "Response is stale"
            normalized_results.append((parameter, ok, value, timestamp))
        results = normalized_results

        cycle_success = any(ok for _, ok, _, _ in results)
        primary_success = any(
            ok and parameter == state.pump_primary_param
            for parameter, ok, _, _ in results
        )

        if primary_success:
            state.rs485_consecutive_failures = 0
            state.rs485_last_success_time = time.monotonic()
            state.rs485_scan_status = "Connected"
        else:
            state.rs485_consecutive_failures += 1

        for parameter, ok, value, timestamp in results:
            if ok:
                state.pump_values[parameter] = value
                state.pump_value_times[parameter] = timestamp
                state.pump_value_failures.discard(parameter)
            else:
                state.pump_value_failures.add(parameter)

        if not primary_success:
            failure_limit = 5
            misses = state.rs485_consecutive_failures
            primary_error = next(
                (str(value) for parameter, ok, value, _ in results
                 if parameter == state.pump_primary_param and not ok),
                "No primary response",
            )
            logger.warning(
                "%s CH%d transient RS485 primary poll miss %d/%d: %s",
                "Edwards" if edwards else "Pfeiffer",
                state.index + 1, misses, failure_limit, primary_error,
            )

            if misses >= failure_limit:
                state.rs485_connected = False
                state.connection_status = ConnectionStatus.DISCONNECTED
                state.status = MeasurementStatus.RS485_NOT_CONNECTED
                state.pump_values.clear()
                state.pump_value_times.clear()
                state.pump_error_code = ""
                state.pump_value_failures.clear()
                state.rs485_consecutive_failures = 0
                if state.rs485_address_mode == "auto":
                    state.rs485_next_scan_time = time.monotonic() + 5.0
                    state.rs485_scan_status = (
                        f"Communication lost after {failure_limit} consecutive polls: "
                        f"{primary_error} · retrying in 5 s"
                    )
                else:
                    state.rs485_next_scan_time = 0.0
                    state.rs485_scan_status = (
                        f"Communication lost after {failure_limit} consecutive polls: "
                        f"{primary_error}"
                    )
                logger.warning(
                    "%s CH%d RS485 connection declared lost after %d consecutive primary misses: %s",
                    "Edwards" if edwards else "Pfeiffer",
                    state.index + 1, failure_limit, primary_error,
                )
                panel.show_message("RS485: NO RESPONSE", state.rs485_scan_status)
                return

            state.rs485_scan_status = (
                f"Connected · transient serial miss {misses}/{failure_limit}"
            )
            self._submit_rs485_poll(state)
            state.pump_error_code = str(
                state.pump_values.get(self.rs485_error_parameter(state), "")
            )
            # Keep the last valid primary value visible during a short retry
            # sequence. This prevents a single missed TC600/Edwards telegram from
            # making the UI bounce through WAITING/SEARCHING.
            if self._show_cached_rs485_primary(state, panel):
                return
            state.status = MeasurementStatus.RS485_WAITING_DATA
            panel.show_message(
                "RS485: WAITING FOR DATA",
                f"{state.rs485_device_name} · retry {misses}/{failure_limit}",
            )
            return

        self._submit_rs485_poll(state)
        state.pump_error_code = str(state.pump_values.get(self.rs485_error_parameter(state), ""))

        if self._show_cached_rs485_primary(state, panel):
            return

        state.status = MeasurementStatus.RS485_WAITING_DATA
        panel.show_message(
            "RS485: WAITING FOR DATA",
            f"{state.rs485_device_name} · address {state.rs485_address:03d}",
        )

    def _finalize_measurement_alarm(self, state):
        if not state.alarm_enabled:
            state.active_alarm_kind = None
            state.active_alarm_text = ""
            state.alarm_condition_evaluated = True
            state.alarm_delay = AlarmDelay()
            return
        if state.status not in {MeasurementStatus.OK, MeasurementStatus.CACHED} and state.alarm_on_measurement_error:
            state.active_alarm_kind = AlarmKind.ERROR
            state.active_alarm_text = "MEASUREMENT UNAVAILABLE"
            state.alarm_condition_evaluated = True
        if not state.alarm_condition_evaluated:
            return
        candidate = (AlarmCondition(state.active_alarm_kind, state.active_alarm_text)
                     if state.active_alarm_kind else None)
        condition = state.alarm_delay.update(candidate, state.alarm_delay_seconds)
        state.active_alarm_kind = condition.kind if condition else None
        state.active_alarm_text = condition.text if condition else ""

    def update_measurements(self) -> None:
        self._finish_rs485_command()
        rows = []
        for state, panel, serial_port in zip(self.channels, self.panels, self.serial_ports):
            state.begin_measurement_cycle()
            try:
                if state.channel_mode == ChannelMode.VACUUM_GAUGE:
                    self._update_vacuum(state, panel, serial_port)
                elif state.channel_mode == ChannelMode.CUSTOM_ANALOG:
                    self._update_custom(state, panel)
                elif state.channel_mode == ChannelMode.RS485_DEVICE and state.index == 1:
                    self._update_rs485_device(state, panel)
                else:
                    state.status = MeasurementStatus.MODE_NOT_SUPPORTED
                    state.connection_status = ConnectionStatus.ERROR
                    panel.show_message("MODE NOT SUPPORTED")
                state._last_logged_error = ""
            except Exception as exc:
                state.status = MeasurementStatus.ERROR
                state.connection_status = ConnectionStatus.ERROR
                state.alarm_condition_evaluated = False
                message = str(exc)
                now = time.monotonic()
                if message != state._last_logged_error or now - state._last_error_log_time >= 60:
                    logger.exception("Channel %d measurement update failed.", state.index + 1)
                    state._last_logged_error, state._last_error_log_time = message, now
                panel.show_message("MEASUREMENT ERROR", message)
            now = time.monotonic()
            if (state.channel_mode == ChannelMode.VACUUM_GAUGE
                    and state.measurement_source == "rs232"
                    and serial_port.last_frame is not None
                    and serial_port.last_frame.get("sensor_name") == state.sensor.name):
                state.degas_monitor.observe(
                    bool(serial_port.last_frame["degas"]),
                    serial_port.last_frame_time, now,
                )
            else:
                state.degas_monitor.tick(now)
            panel.update_degas_badge()
            state.last_valid = state.status == MeasurementStatus.OK
            if not state.last_valid:
                if state.status != MeasurementStatus.CACHED:
                    state.current_value = float("nan")
                self._append_graph_gap(state)
            self._finalize_measurement_alarm(state)
            for event in state.observe_alarm_transition():
                self._record_alarm_event(state.index, event)
            panel.refresh_alarm_ui()
            panel.update_graph_data()
            rows.append(self.channel_csv_values(state))
        self.update_alarm_output()
        self.update_status_bar()
        if self.recording and self.csv_writer:
            self._write_measurement_record(rows)


    def render_graphs(self) -> None:
        """Render visible graph pages independently from acquisition."""

        if QApplication.activeModalWidget() is not None:
            return

        for panel in self.panels:
            if not panel.isVisible():
                continue
            if panel.stack.currentIndex() != 0:
                continue
            panel.render_graph()

    def channel_csv_values(
        self,
        state: ChannelState,
    ) -> list[Any]:
        return channel_diagnostic_values(
            state,
            self.rs485_parameter_meta,
        )



    def toggle_recording(self, checked: bool) -> None:
        if not checked:
            self.stop_recording()
            return

        name, ok = TouchKeyboardDialog.get_text(
            self,
            title="Start recording",
            prompt="Recording name:",
            value=self.recording_name or "Measurement",
        )
        if not ok:
            self.record_button.setChecked(False)
            return

        clean = sanitize_recording_name(name)
        RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)

        duplicate = False
        for existing in RECORDINGS_DIR.glob("*.csv"):
            existing_name = re.sub(
                r"^\d{4}-\d{2}-\d{2}_\d{6}_",
                "",
                existing.stem,
            )
            if (
                existing_name == clean
                or re.fullmatch(
                    re.escape(clean) + r"_\d+",
                    existing_name,
                )
            ):
                duplicate = True
                break

        if duplicate:
            answer = QMessageBox.question(
                self,
                "Recording name already exists",
                (
                    f'A recording named "{name.strip() or "Measurement"}" '
                    "already exists.\n\n"
                    "Create another recording with this name?"
                ),
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.record_button.setChecked(False)
                return

        filename = unique_path(
            RECORDINGS_DIR
            / f"{datetime.now():%Y-%m-%d_%H%M%S}_{clean}.csv"
        )

        try:
            self.recording_options = {name: getattr(self, name) for name in (
                "recording_mode", "record_include_environment", "record_include_status",
                "record_include_sensor_voltage", "record_include_gas_calibration",
                "record_include_rs485_secondary",
            )}
            self.recording_error = ""
            self.csv_file = filename.open(
                "w",
                newline="",
                encoding="utf-8",
            )
            self.csv_writer = csv.writer(
                self.csv_file,
                delimiter=";",
            )
            (
                self.recording_keys,
                self.recording_header,
            ) = self._build_recording_schema()
            self.csv_writer.writerow(
                self.recording_header
            )
            self.csv_file.flush()
            atomic_write_json(filename.with_suffix(".metadata.json"), {
                "software_version": SOFTWARE_VERSION,
                "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "simulation": not self.hardware_mode,
                "adc_gain": ADS1115_GAIN,
                "divider_multiplier": self.divider_multiplier,
                "channels": [channel.to_config() for channel in self.channels],
                "cached_values_policy": "Display only; cached primary values are blank in measurement CSV columns.",
            })
            self.record_start = time.monotonic()
            self.recording = True
            self.recording_name = name.strip()
            self.record_button.setText("Stop recording")
            self.record_button.setProperty(
                "recording",
                True,
            )
            self.record_button.style().unpolish(
                self.record_button
            )
            self.record_button.style().polish(
                self.record_button
            )
            self.update_status_bar()
        except (OSError, ValueError, csv.Error) as exc:
            self.stop_recording()
            logger.exception(
                "Could not start CSV recording."
            )
            QMessageBox.critical(
                self,
                "File error",
                str(exc),
            )
            self.record_button.setChecked(False)

    def save_settings(self) -> None:
        data = dict(self.config)
        data.update(
            {
                "config_version": CONFIG_VERSION,
                "display_mode": self.display_mode,
                "ui_theme": self.ui_theme,
                "dark_mode": self.dark_mode,
                "ui_scale": self.ui_scale,
                "pressure_scale": self.pressure_scale,
                "input_mode": self.requested_input_mode,
                "divider_ratio": VOLTAGE_DIVIDER_RATIO,
                "ads_gain": ADS1115_GAIN,
                "tmp112_address": TMP112_ADDRESS,
                "fan_gpio": FAN_GPIO,
                "fan_auto": self.fan_auto,
                "fan_on_c": self.fan_on_c,
                "fan_off_c": self.fan_off_c,
                "fan_manual_on": self.fan_manual_on,
                "buzzer_gpio": BUZZER_GPIO,
                "alarm_buzzer_enabled": self.alarm_buzzer_enabled,
                "alarm_audio_enabled": self.alarm_audio_enabled,
                "alarm_audio_volume": self.alarm_audio_volume,
                "recording_mode": self.recording_mode,
                "record_include_environment": self.record_include_environment,
                "record_include_status": self.record_include_status,
                "record_include_sensor_voltage": self.record_include_sensor_voltage,
                "record_include_gas_calibration": self.record_include_gas_calibration,
                "record_include_rs485_secondary": self.record_include_rs485_secondary,
                "serial_devices": [
                    port.device for port in self.serial_ports
                ],
                "channels": [
                    channel.to_config() for channel in self.channels
                ],
            }
        )

        if data == self.config:
            return
        self._config_writer.save(data)
        self.config = data

    def closeEvent(self, event) -> None:
        """Put outputs and files into a defined state before the GUI exits."""

        for timer_name in (
            "graph_render_timer",
            "timer",
            "environment_timer",
        ):
            timer = getattr(self, timer_name, None)
            if timer is not None:
                timer.stop()

        try:
            self.stop_recording()
        except Exception:
            logger.exception("Failed to stop recording during shutdown.")

        try:
            self.save_settings()
            self._config_writer.close()  # Flush last settings before leaving.
        except Exception:
            logger.exception("Failed to save settings during shutdown.")

        for port in self.serial_ports:
            try:
                port.close()
            except Exception:
                logger.exception("Failed to close serial port.")

        try:
            self._closing = True
            self._cancel_rs485_work()
            self.rs485_worker.close(self.rs485_port.close_gpio)
            self.rs485_worker.join(timeout=1.0)
        except Exception:
            logger.exception("Failed to close RS485 transport.")

        if hasattr(self.source, "close"):
            self.source.close()
        for resource_name, resource in (
            ("temperature sensor", self.temperature_sensor),
            ("fan output", self.fan_output),
            ("alarm output", self.alarm_manager),
        ):
            try:
                resource.close()
            except Exception:
                logger.exception(
                    "Failed to close %s.",
                    resource_name,
                )

        event.accept()

def main() -> int:
    configure_logging(LOG_DIR)
    logger.info("Starting %s.", APP_TITLE)
    # --kiosk is an application flag, not a Qt platform argument.
    kiosk_mode = "--kiosk" in sys.argv[1:]
    qt_args = [arg for arg in sys.argv if arg != "--kiosk"]
    app = QApplication(qt_args)
    app.setApplicationName(APP_TITLE)
    app.setFont(QFont("Arial", 10))
    window = GaugeController()
    if kiosk_mode:
        window.showFullScreen()  # Covers the desktop and taskbar.
    elif window.hardware_mode:
        window.showMaximized()  # Normal interactive desktop operation.
    else:
        window.show()

    # Freeze diagnostics are intentionally separate from acquisition. The
    # worker never calls Qt; the GUI timer only updates a timestamp and
    # reports modal-dialog transitions to the normal application log.
    ui_freeze_monitor = UiFreezeMonitor(LOG_DIR / "ui_freeze.log", timeout_s=7.0)
    ui_freeze_monitor.start()
    previous_modal = [None]
    ui_health_timer = QTimer(app)
    ui_health_timer.setInterval(500)

    def ui_heartbeat() -> None:
        modal = QApplication.activeModalWidget()
        description = (
            f"{modal.metaObject().className()}: {modal.windowTitle()} "
            f"(visible={modal.isVisible()})"
            if modal is not None else "None"
        )
        ui_freeze_monitor.heartbeat(description)
        if description != previous_modal[0]:
            logger.info("UI active modal: %s", description)
            previous_modal[0] = description

    ui_health_timer.timeout.connect(ui_heartbeat)
    ui_health_timer.start()
    app.aboutToQuit.connect(ui_freeze_monitor.stop)
    try:
        return app.exec()
    finally:
        ui_freeze_monitor.stop()


if __name__ == "__main__":
    raise SystemExit(main())
