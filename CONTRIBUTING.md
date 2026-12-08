# Contributing to the Vacuum Gauge Controller

Thank you for helping improve the controller. Contributions to the software, device profiles, tests and documentation are welcome.

## Before you start

- Search the existing issues and pull requests for related work.
- Open an issue before making substantial architectural changes or adding a new hardware protocol so the approach can be discussed.
- Fork the repository, clone your fork and create a descriptive branch from `main`.
- Keep unrelated changes in separate pull requests. Preserve compatibility with existing configurations unless a migration is deliberately agreed and tested.

## Development and verification

Use the desktop installation steps in [README.md](README.md) and run the test suite from the repository root:

```bash
python -m unittest discover -s tests -v
```

For GUI tests use `QT_QPA_PLATFORM=offscreen` in headless environments. On real hardware follow the [on-device acceptance checks](tests/README.md). Never report a test as passing if it was skipped or was not performed. The desktop simulation is not evidence that a command or wiring arrangement works on a physical instrument.

When contributing an instrument profile or serial protocol, identify the exact device model, manual edition, relevant protocol references, firmware if known, and actual test coverage. Verify units, ranges, checksums, acknowledgement handling, stale data and safe failure behavior as applicable. Read-only operations must not inadvertently trigger equipment actions. Do not introduce unreviewed automatic write retries or changes to safety-related controls.

See the [analog sensor](sensors/README_ADDING_SENSORS.md) and [RS485](rs485_devices/README_ADDING_RS485_DEVICES.md) profile guides. Add or update regression tests for changed behavior where practical. Do not include proprietary manufacturer documents or copied code unless you have permission to redistribute them.

## Pull requests

1. Describe what changed and why; reference the related issue when available.
2. List tests performed, skipped and not performed, including real hardware testing if applicable.
3. Note effects on configuration, hardware compatibility, installation and existing recordings.
4. Add screenshots for visual changes if helpful; remove private information first.
5. Keep `app_version.py` unchanged for ordinary contributions. The maintainer coordinates official version numbers and releases.

The maintainer reviews changes before they are merged into the official repository. Passing automated checks does not guarantee acceptance or safe operation on real hardware.

## Contribution terms

By submitting a contribution for inclusion, you confirm that you have the right to submit it and authorize its distribution as part of this project under the [project license](LICENSE.txt). You retain copyright in your contribution. Clearly identify separately licensed third-party material and discuss compatibility before including it. This contribution policy does not grant the maintainer a separate right to commercially relicense a contributor's work; any additional rights require a separate agreement.

Do not submit secrets, private configuration, logs, recordings or identifying information. Treat other contributors respectfully and keep discussions constructive.
