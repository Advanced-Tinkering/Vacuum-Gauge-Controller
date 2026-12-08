from __future__ import annotations

import csv
import math
import os
import re
import shutil
import string
from pathlib import Path
from typing import Iterable


def sanitize_recording_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", str(name).strip()).strip("_")
    return cleaned or "Measurement"


def human_size(size_bytes: int) -> str:
    size = float(max(0, size_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024.0 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size_bytes} B"


def load_semicolon_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    with Path(path).open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle, delimiter=";")
        try:
            header = next(reader)
        except StopIteration:
            return [], []
        return header, [list(row) for row in reader]


def numeric_columns(header: list[str], rows: list[list[str]]) -> list[int]:
    result: list[int] = []
    excluded = {
        "Timestamp",
        "Record Type",
        "Event Type",
        "Event Kind",
        "Event Text",
        "Channel 1 Status",
        "Channel 2 Status",
        "Channel 1 Alarm",
        "Channel 2 Alarm",
    }

    for index, name in enumerate(header):
        if name in excluded:
            continue
        numeric = 0
        nonempty = 0
        for row in rows:
            if index >= len(row):
                continue
            value = row[index].strip()
            if not value:
                continue
            nonempty += 1
            try:
                float(value)
            except ValueError:
                continue
            numeric += 1
            if numeric >= 3:
                break
        if numeric and numeric >= min(3, max(1, nonempty)):
            result.append(index)
    return result


def _linux_external_mounts() -> list[Path]:
    mounts: list[Path] = []
    proc = Path("/proc/mounts")
    if not proc.exists():
        return mounts

    try:
        lines = proc.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return mounts

    prefixes = ("/media/", "/run/media/", "/mnt/")
    for line in lines:
        fields = line.split()
        if len(fields) < 2:
            continue
        mount = fields[1].replace("\\040", " ")
        if not mount.startswith(prefixes):
            continue
        path = Path(mount)
        try:
            if path.is_dir() and os.access(path, os.W_OK):
                mounts.append(path)
        except OSError:
            continue
    return mounts


def _windows_external_mounts() -> list[Path]:
    mounts: list[Path] = []
    for letter in string.ascii_uppercase[3:]:  # D: and above
        path = Path(f"{letter}:\\")
        if path.exists():
            mounts.append(path)
    return mounts


def find_external_mounts() -> list[Path]:
    candidates = (
        _windows_external_mounts()
        if os.name == "nt"
        else _linux_external_mounts()
    )
    unique: list[Path] = []
    seen: set[str] = set()
    for path in candidates:
        key = str(path.resolve()) if path.exists() else str(path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def export_recording(source: Path, destination_dir: Path) -> Path:
    source = Path(source)
    destination_dir = Path(destination_dir)
    if not source.is_file():
        raise FileNotFoundError(source)
    if not destination_dir.is_dir():
        raise NotADirectoryError(destination_dir)

    free = shutil.disk_usage(destination_dir).free
    metadata = source.with_suffix(".metadata.json")
    size = source.stat().st_size + (metadata.stat().st_size if metadata.exists() else 0)
    if size > free:
        raise OSError("Not enough free space on the destination drive.")

    destination = destination_dir / source.name
    shutil.copy2(source, destination)
    if metadata.exists():
        shutil.copy2(metadata, destination.with_suffix(".metadata.json"))
    return destination


def unique_path(path: Path) -> Path:
    """Return path or a numbered sibling if it already exists."""

    path = Path(path)
    if not path.exists():
        return path
    for index in range(2, 10_000):
        candidate = path.with_name(f"{path.stem}_{index}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise OSError("Could not create a unique recording filename.")


def _format_elapsed_time(value: str) -> str:
    """Return a compact hh:mm:ss.mmm representation when possible."""

    try:
        seconds = max(0.0, float(value))
    except (TypeError, ValueError):
        return str(value)

    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    remaining = seconds % 60
    return f"{hours:02d}:{minutes:02d}:{remaining:06.3f}"


def _format_pressure_scientific(value: float) -> str:
    """Format pressure like the live display without excessive decimals."""

    if not math.isfinite(value):
        return ""

    mantissa, exponent = f"{value:.3e}".split("e")
    return f"{mantissa}e{int(exponent)}"


def recording_pressure_table(
    header: list[str],
    rows: list[list[str]],
) -> tuple[list[str], list[list[str]]]:
    """Build a compact one-row-per-time pressure table for the device UI."""

    output_header = [
        "Time",
        "CH1 Device",
        "CH1 Pressure",
        "CH1 Unit",
        "CH2 Device",
        "CH2 Pressure",
        "CH2 Unit",
    ]
    if not header or not rows:
        return output_header, []

    index = {name: i for i, name in enumerate(header)}

    elapsed_index = index.get("Elapsed Time [s]")
    if elapsed_index is None:
        elapsed_index = index.get("elapsed_s")

    timestamp_index = index.get("Timestamp")
    if timestamp_index is None:
        timestamp_index = index.get("timestamp")

    record_type_index = index.get("Record Type")
    if record_type_index is None:
        record_type_index = index.get("record_type")

    def cell(row: list[str], column: int | None) -> str:
        if column is None or column >= len(row):
            return ""
        return row[column].strip()

    channel_specs: dict[int, dict[str, object]] = {}

    for channel in (1, 2):
        device_index = index.get(f"Channel {channel} Device")
        if device_index is None:
            device_index = index.get(f"ch{channel}_device")

        pressure_index = None
        unit = ""

        pattern = re.compile(
            rf"^Channel {channel} Pressure(?: \[(.*?)\])?$"
        )
        for column, name in enumerate(header):
            match = pattern.fullmatch(name)
            if match:
                pressure_index = column
                unit = match.group(1) or ""
                break

        mode_index = None
        name_index = None
        unit_index = None

        if pressure_index is None:
            pressure_index = index.get(
                f"Channel {channel} Primary Value"
            )
            name_index = index.get(
                f"Channel {channel} Primary Value Name"
            )
            unit_index = index.get(
                f"Channel {channel} Primary Unit"
            )
            mode_index = index.get(
                f"Channel {channel} Mode"
            )

        if pressure_index is None:
            pressure_index = index.get(
                f"ch{channel}_primary_value"
            )
            name_index = index.get(
                f"ch{channel}_primary_name"
            )
            unit_index = index.get(
                f"ch{channel}_primary_unit"
            )
            mode_index = index.get(
                f"ch{channel}_mode"
            )

        if pressure_index is not None:
            channel_specs[channel] = {
                "device": device_index,
                "pressure": pressure_index,
                "unit": unit,
                "unit_index": unit_index,
                "mode": mode_index,
                "name": name_index,
            }

    output_rows: list[list[str]] = []

    for row_number, row in enumerate(rows):
        if record_type_index is not None:
            record_type = cell(row, record_type_index)
            if record_type and record_type != "MEASUREMENT":
                continue

        if elapsed_index is not None:
            time_text = _format_elapsed_time(
                cell(row, elapsed_index)
            )
        elif timestamp_index is not None:
            time_text = cell(row, timestamp_index)
        else:
            time_text = str(row_number + 1)

        output_row = [time_text]
        has_pressure = False

        for channel in (1, 2):
            spec = channel_specs.get(channel)
            if spec is None:
                output_row.extend(["", "", ""])
                continue

            mode_index = spec["mode"]
            if mode_index is not None:
                mode = cell(row, int(mode_index))
                if mode and mode != "vacuum_gauge":
                    output_row.extend(["", "", ""])
                    continue

            name_index = spec["name"]
            if name_index is not None:
                value_name = cell(row, int(name_index))
                if value_name and "pressure" not in value_name.lower():
                    output_row.extend(["", "", ""])
                    continue

            pressure_text = cell(row, int(spec["pressure"]))
            try:
                pressure_value = float(pressure_text)
            except (TypeError, ValueError):
                pressure_value = math.nan

            if not math.isfinite(pressure_value):
                output_row.extend(["", "", ""])
                continue

            unit_text = str(spec["unit"])
            unit_index = spec["unit_index"]
            if unit_index is not None:
                unit_text = cell(row, int(unit_index)) or unit_text

            output_row.extend([
                cell(row, spec["device"]),
                _format_pressure_scientific(pressure_value),
                unit_text,
            ])
            has_pressure = True

        if has_pressure:
            output_rows.append(output_row)

    return output_header, output_rows
