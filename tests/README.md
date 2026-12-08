# Regression tests

Run from the project directory after installing `requirements-desktop.txt`
(or `requirements-raspberrypi.txt` on the Pi):

```bash
python -m unittest discover -s tests -v
```

The suite includes pure-Python helpers and offscreen Qt controller tests.
`test_reliability.py` selects the Qt offscreen platform before importing the
application, uses simulated hardware, and writes recordings to temporary
folders. No PCB, GPIO, I2C or serial hardware is required. Application settings
are not saved by these tests.

Coverage includes serial frame freshness and parsing, primary and secondary
RS485 failures, cancellation on channel changes, recording format stability and
write failures, missing-temperature fan behavior, alarm delay/hysteresis, reader
recovery and serialized hardware cleanup. Existing tests also cover formulas,
configuration backup, profile validation, graph helpers and interface contracts.

`test_edwards.py` covers the documented Edwards wire protocol, addressing,
acknowledgements, command bounds, status decoding, temperature sentinel and
electrical scaling, as well as actual controller/dialog operation with a simulated
pump. Discovery and polling are checked to remain read-only. No physical pump
is started by any test.

`test_v265_reliability.py` covers echo rejection and independent command readback,
error-reset outcomes, separate display/alarm freshness, the five-primary-miss
threshold, obsolete queued commands, calibration capture and recording locks,
raw voltage range enforcement, semantic configuration recovery and sidecar export.

## On-device acceptance checks

- Confirm the actual Pi model, OS, display, supply, PCB revision and wiring.
- Check both analog channels against independent references, identification and serial data freshness; test disconnect/reconnect, gas correction, optional calibration and smoothing.
- Verify short and long selectors (including two, nine and 20+ options), long labels, Cancel, Escape, numeric and alphanumeric keyboards, graph scaling, layout changes and Settings responsiveness on the actual touchscreen.
- Verify recording, metadata version, sidecar export, rename and deletion; test settings persistence, kiosk start/exit and autostart removal.
- Verify alarm delay/hysteresis and missing-data behavior with safe test conditions; verify fan/buzzer and missing-temperature fail-safe behavior.
- Test supported pump read-only communication first, then deliberate controls only under safe conditions and according to instrument manuals. No automatic test establishes the real hardware wiring, protocol compatibility or safe operation.
