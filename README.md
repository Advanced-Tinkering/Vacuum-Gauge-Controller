# Vacuum Gauge Controller

A Raspberry Pi-based, dual-channel vacuum gauge and pump controller I developed for the hobby community. The application uses Python and PySide6 and is designed for Controller I featured in this video: https://youtu.be/wF_3V5OlWSw

You can find all the files for the PCB here: https://www.patreon.com/AdvancedTinkering/posts/raspberry-pi-and-177236522

This repository is intended for community collaboration on the controller software. Bug reports, instrument profiles, documentation improvements and pull requests are welcome.

**Initial repository release:** V2.84  
**License:** [Advanced Tinkering Vacuum Gauge Controller Source-Available License v1.0](LICENSE.txt)

## Features

- Two measurement channels with support for vacuum gauges and custom 0–10 V analog sensors.
- ADS1115 analog acquisition, optional two-point analog voltage calibration and smoothing.
- Supported serial gauge profiles, including INFICON BPG402-S, PCR260 and PSG50X/PSG51X profiles (check the exact instrument and wiring).
- Channel 2 can alternatively communicate with supported RS485 pump controllers, including Pfeiffer TC400 and TC600/TC750 and Edwards nXDS/nXR/nXL variants. Compatibility depends on the exact model and firmware; not every variant has been tested.
- Touchscreen controls, on-screen keyboards, graphical display, alarms, cooling control, recording and diagnostics.
- Desktop simulation and regression tests that do not require a physical controller.

## Hardware

The hardware design files for the V2.2 Vacuum Gauge Controller are available in the [hardware directory](hardware/README.md).

The hardware documentation includes:

- Editable EasyEDA Pro project
- Main controller and Raspberry Pi adapter schematics
- Bills of materials (BOM)
- STEP model of the enclosure
- Hardware connector and wiring documentation

Hardware and software revisions are maintained independently. Hardware improvements and community contributions are welcome.


## Documentation

| Document | Contents |
| --- | --- |
| [Software & Installation Guide (PDF)](docs/Software_Installation_Guide_V2.84_Final.pdf) | First installation, Raspberry Pi setup and kiosk operation |
| [Hardware Connector Guide (PDF)](docs/Hardware_Connector_Guide_V2.2_Final.pdf) | Connector and hardware interface information for PCB V2.2 |
| [Software reference](README_SOFTWARE.md) | Detailed application behavior, installation and instrument-specific information |
| [Extended feature reference](README_V2_FEATURES.md) | Hardware mappings and technical details |
| [Analog sensor profiles](sensors/README_ADDING_SENSORS.md) | Adding and modifying analog sensor profiles |
| [RS485 device profiles](rs485_devices/README_ADDING_RS485_DEVICES.md) | Adding RS485 device profiles |
| [Regression tests](tests/README.md) | Test suite and on-device acceptance checks |

## Installation on Raspberry Pi

Follow the [Software & Installation Guide](docs/Software_Installation_Guide_V2.84_Final.pdf) for the complete setup, including operating-system configuration and hardware interfaces. The supplied UART overlay configuration targets Raspberry Pi 4 (BCM2711) with Raspberry Pi OS Desktop. Other Pi models and operating-system configurations are not verified for this release.

Keep the entire software directory together, including the sensor and device profiles. Download a tagged release when available rather than using an unreviewed development snapshot. Back up `config.json`, `config.backup.json`, custom sensor profiles and recordings before updating an existing installation.

## Desktop development and tests

From the repository root, create a local Python environment:

```bash
python -m venv .venv
```

Activate it on Windows (PowerShell):

```powershell
.\.venv\Scripts\Activate.ps1
```

Or on Linux/macOS:

```bash
source .venv/bin/activate
```

Install the desktop requirements and launch the application:

```bash
python -m pip install -r requirements-desktop.txt
python main.py
```

Use the simulation input mode for development without hardware. The Raspberry Pi uses its separate `requirements-raspberrypi.txt` file and installation instructions.

Run the regression tests from the repository root:

```bash
python -m unittest discover -s tests -v
```

The GitHub Actions workflow runs syntax checks and the regression suite in an offscreen Qt environment. It does not replace on-device acceptance tests.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the fork and pull-request workflow, testing expectations and contribution terms. Use GitHub Issues to report reproducible bugs or propose instrument support and new features. Report potential security or safety-sensitive defects as described in [SECURITY.md](SECURITY.md).

Please do not commit local settings, logs, recordings, saved personal sensor profiles, credentials or other identifying information.

## Hardware and safety

This repository contains the software and its associated installation and connector guides. The separate complete hardware design package (schematics, PCB design, BOM and enclosure CAD) is not included in this repository snapshot.

The controller can monitor and issue commands to physical vacuum equipment. Verify hardware wiring, instrument compatibility, alarm behavior and command effects according to the instrument documentation before using the controller on real equipment. Do not rely on the application as the sole protective measure for hazardous operations. Software monitoring and alarms stop when the application exits. Automated tests do not establish safe hardware operation.

## License

This is **source-available software**, not an OSI-approved open-source project. The [full license](LICENSE.txt) permits personal, educational, research and internal professional/business use, modification, and free sharing subject to its conditions. Commercial resale of covered controllers and software is restricted and requires prior written permission, subject to the license's express exceptions, including commissioned fabrication for the customer's own use.

The full license text controls if this summary differs from it. Third-party components remain subject to their own licenses. For commercial licensing inquiries, contact Advanced Tinkering.
