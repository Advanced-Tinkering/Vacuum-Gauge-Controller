# Sensor profiles

## Basic principle

Every sensor is stored as one separate JSON file directly inside:

    sensors/

The program automatically loads all JSON files from this folder:

- when the program starts
- whenever the Settings window is opened

No menu command is required.

To add a sensor:

1. Open `sensors/templates/`.
2. Copy the most suitable blank template.
3. Paste the copy directly into `sensors/`.
4. Rename the copied file.
5. Open it with a text editor.
6. Enter the sensor data.
7. Save the file.
8. Open Settings in the program.

The new sensor then appears automatically in the Sensor dropdown.

Files inside subfolders are ignored. Therefore templates and backups can safely
remain in subfolders.

## Folder structure

```text
sensors/
├── BPG402-S.json
├── PSG5xx.json
├── My_new_sensor.json
├── README_ADDING_SENSORS.md
└── templates/
    ├── blank_sensor_without_gas_calibration.json
    ├── blank_sensor_single_gas_range.json
    └── blank_sensor_multiple_gas_ranges.json
```

## Which template should be used?

### No gas calibration

Use:

    blank_sensor_without_gas_calibration.json

Choose this when the manufacturer only provides a voltage-to-pressure formula
and no gas-dependent correction factors.

### One gas-calibration range

Use:

    blank_sensor_single_gas_range.json

Choose this when one correction-factor table applies over the whole calibrated
pressure range.

### Multiple pressure-dependent gas-calibration ranges

Use:

    blank_sensor_multiple_gas_ranges.json

Choose this when different correction-factor tables apply in different pressure
ranges.

## Complete JSON structure

```json
{
  "name": "My sensor",
  "profile": {
    "formula": "10 ** ((U - c) / slope)",
    "parameters": {
      "slope": 1.286
    },
    "valid_voltage_min": 1.9,
    "valid_voltage_max": 10.0,
    "pressure_min_mbar": 0.0005,
    "pressure_max_mbar": 1000.0,
    "units": {
      "mbar": {
        "c": 6.143,
        "to_mbar": 1.0
      },
      "Pa": {
        "c": 3.572,
        "to_mbar": 0.01
      },
      "Torr": {
        "c": 6.304,
        "to_mbar": 1.333223684
      }
    },
    "gas_calibration": {
      "reference_gas": "Air",
      "regions_mbar": []
    }
  }
}
```

## Sensor name

```json
"name": "My sensor"
```

The name is shown in the Sensor dropdown.

Each name should be unique. If two files use the same name, the profile loaded
later alphabetically replaces the earlier one.

## Voltage-to-pressure formula

```json
"formula": "10 ** ((U - c) / slope)"
```

`U` is the actual sensor output voltage after the hardware voltage-divider
correction.

Supported operators:

    +  -  *  /  **  %

Supported functions:

    log10(x)
    ln(x)
    exp(x)
    sqrt(x)
    abs(x)

Examples:

```json
"formula": "U * scale + offset"
```

```json
"formula": "10 ** ((U - c) / 1.286)"
```

```json
"formula": "exp(a * U + b)"
```

## Parameters common to all units

```json
"parameters": {
  "slope": 1.286,
  "offset": 0.25
}
```

These values can be used directly in the formula.

Use `parameters` for constants that do not depend on the selected pressure unit.

## Pressure units

Each selectable unit is defined under `units`.

```json
"units": {
  "mbar": {
    "c": 6.143,
    "to_mbar": 1.0
  },
  "Pa": {
    "c": 3.572,
    "to_mbar": 0.01
  }
}
```

Unit-dependent constants such as `c` are passed into the formula.

## Meaning of `to_mbar`

`to_mbar` converts one unit of the selected pressure unit into mbar.

Examples:

    1 mbar = 1 mbar              -> 1.0
    1 Pa = 0.01 mbar             -> 0.01
    1 Torr = 1.333223684 mbar    -> 1.333223684
    1 kPa = 10 mbar              -> 10.0

The software uses mbar internally for:

- validating the sensor pressure range
- comparing pressure alarm limits
- selecting pressure-dependent gas-calibration tables

`to_mbar` does not change the manufacturer formula. It only creates a common
internal comparison basis.

## Valid voltage range

```json
"valid_voltage_min": 1.9,
"valid_voltage_max": 10.0
```

Use the valid measurement-signal range from the manufacturer manual, not merely
the absolute electrical output range.

## Valid pressure range

```json
"pressure_min_mbar": 0.0005,
"pressure_max_mbar": 1000.0
```

These values must always be entered in mbar.

They determine when the software displays:

    OUTSIDE SENSOR RANGE

## Sensor without gas correction

```json
"gas_calibration": {
  "reference_gas": "Air",
  "regions_mbar": []
}
```

No gas correction is applied.

## Gas correction formula

When calibration factors are present, the software calculates:

    effective pressure = C × indicated pressure

`indicated pressure` is the pressure returned by the voltage-to-pressure formula.

`C` is selected from the active pressure range and selected gas.

## One gas-calibration range

```json
"gas_calibration": {
  "reference_gas": "Air",
  "regions_mbar": [
    {
      "name": "Entire calibrated range",
      "min": null,
      "max": null,
      "min_inclusive": true,
      "max_inclusive": true,
      "factors": {
        "Air": 1.0,
        "N2": 0.9,
        "Ar": 1.7
      }
    }
  ]
}
```

## Multiple pressure-dependent ranges

```json
"regions_mbar": [
  {
    "name": "Below 1e-3 mbar",
    "min": null,
    "max": 0.001,
    "min_inclusive": true,
    "max_inclusive": false,
    "factors": {
      "Air": 1.0,
      "Ar": 1.7
    }
  },
  {
    "name": "1e-3 to below 1 mbar",
    "min": 0.001,
    "max": 1.0,
    "min_inclusive": true,
    "max_inclusive": false,
    "factors": {
      "Air": 1.0,
      "Ar": 1.4
    }
  }
]
```

All pressure-range limits are entered in mbar.

`null` means that no lower or upper boundary exists.

The program uses the first matching range. Avoid accidental gaps and overlaps.

## Missing gas factor

A gas does not need to have a factor in every pressure range.

When the selected gas has no factor in the active range, the software uses
`C = 1` and displays that no factor is specified.

Do not invent missing correction factors.

## Optional technical information

The following fields are optional:

```json
"models": "Model A, Model B",
"measurement_principle": "Thermal conductance according to Pirani",
"output_signal": "0–10 V",
"measurement_range": "1e-4 to 1000 mbar",
"error_signal": "Below 0.5 V",
"accuracy": "15% of reading",
"repeatability": "5% of reading",
"stabilization_time": "10 min",
"analog_connection": "Pin 2 and Pin 12",
"reference": "Manufacturer manual and revision"
```

They are shown under Sensor Details but do not affect the pressure calculation.

## JSON syntax rules

JSON requires:

- double quotation marks
- decimal points instead of decimal commas
- lowercase `true`, `false`, and `null`
- commas between entries
- no comma after the final entry

Correct:

```json
"pressure_min_mbar": 0.0005
```

Incorrect:

```text
'pressure_min_mbar': 0,0005
```

## Validation

When Settings is opened, each JSON file is checked independently.

A faulty file is ignored. The other valid sensors are still loaded.

A warning lists:

- the filename
- the reason the file could not be loaded

Before using a sensor, verify:

- formula against the manual
- formula constants
- all unit conversions
- voltage limits
- pressure limits
- gas-correction definition
- calibration pressure ranges
- known voltage-pressure test points
- Sensor Details calculation

## Backups

Store backup JSON files in a subfolder such as:

    sensors/backups/

Only JSON files directly inside `sensors/` are loaded.
