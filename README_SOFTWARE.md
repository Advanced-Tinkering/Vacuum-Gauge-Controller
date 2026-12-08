# Raspberry Pi Gauge Controller V2.84

Dual-channel Python/PySide6 controller for the Advanced Tinkering V2.2 PCB.

## Start here

- Use the [Software & Installation Guide](docs/Software_Installation_Guide_V2.84_Final.pdf) for first installation and kiosk setup.
- The supplied UART3/UART5 overlays target Raspberry Pi 4 (BCM2711). The installation guide assumes Raspberry Pi OS Desktop with `/boot/firmware/config.txt`. Other Pi models, OS releases and display configurations are not verified for this release. The exact original OS build and display model are not specified in the source materials.
- Both channels support vacuum gauges and reusable custom 0-10 V analog sensor profiles. Channel 2 can alternatively communicate with supported RS485 devices, including Pfeiffer TC400 and TC600/TC750 and Edwards nXDS/nXR/nXL variants. Check each instrument manual and profile.
- See `README_V2_FEATURES.md` for hardware mappings and extended feature reference. See `tests/README.md` for verification.
- This project is source-available under the accompanying `LICENSE.txt`, not an OSI-approved open-source license.

## Touchscreen interface and diagnostics

The embedded touch selector uses 88 px option buttons, 9 px gaps, adaptive columns and scrolling for long lists. Cancel stays in the lower-right footer. Numeric and text entry use built-in keyboards; no system-wide keyboard is required. Dialogs are attached to the active Settings window and use nonblocking interaction. The watchdog writes Python thread stacks to `logs/ui_freeze.log` if the event loop stops responding; `logs/gauge_controller.log` records modal-dialog information. It does not reset or kill the controller. Check short and long selectors, numeric alarm entry, Settings, Hardware Diagnostics and Recordings on the real touchscreen.

## RS232 Degas verification and responsive large-value display

For the INFICON BPG402-S (and existing compatible hot-cathode serial profiles),
**Start Degas** does not by itself imply that Degas is active. The interface first
shows **DEGAS REQUESTED** and waits for a fresh, valid RS232 status frame with
status byte bits 1:0 equal to `11` (the BPG402-S hardware-reported Degas state).
Only then does it display **DEGAS ACTIVE**. The badge estimates the three-minute
maximum duration but does **not** use that timer to claim Degas is still active.
A new status without Degas confirms completion, including an explicit Stop Degas.
The interface reports unsuccessful confirmation after about five seconds and
reports an unknown state after losing fresh serial status during an active cycle.
Detailed live feedback appears in Settings → Channel → Advanced → RS232 gauge control.
A confirmed Degas state means the gauge electronics report the Degas mode, not
that grid temperature or emission current was independently measured.

**Important:** Degas is permitted only in the manufacturer-specified operating
conditions, including the required low pressure and active hot cathode. The
software does not independently enforce the sensor's physical conditions.

For **Large value only**, the pressure label now adjusts its font to its actual
available width and height. Switching between one and two channels forces the
channel panel to refresh even if no individual channel setting was modified;
there is no longer a need to switch to Graph and back to correct clipped text.


## Touchscreen input

The controller includes built-in on-screen keyboards. Tap an alarm limit or another numeric
Settings field to open a numeric keypad with digits, decimal point, scientific
`e` notation, `+`, `-`, Backspace and Clear. Select **Use value** to update the
field, or **Cancel** to leave the previous value unchanged. Numeric validation
still runs when saving Settings. Click **Record** to enter a recording name using
the built-in alphanumeric keyboard; renaming a stored recording uses the same
keyboard. Both work without installing a system-wide virtual keyboard. The numeric keyboard
uses lowercase `e` consistently with the pressure display, and the recording name
keyboard has a compact entry field without a redundant prompt label.




Internal regression tests are available in `tests/` and can be run with `python -m unittest discover -s tests -v`.

Core runtime-state, profile-validation, graph, configuration, and diagnostic-recording helpers are separated into small pure-Python modules and covered by regression tests.

## Combined gas and correction display

In vacuum-gauge mode, the dashboard has one compact **Measured gas / Correction**
card. Its second line places the selected gas directly alongside the currently
applied correction, for example `Ar  |  C = 0.8`. It replaces the two separate
cards without adding a row or reducing graph height. **Settings > Channel >
Display > Measured gas & correction** shows or hides the entire card.

The selected reference gas (normally `Air`) always shows `C = 1`, since no
additional gas correction is necessary. For other gases, the card shows the
active factor where the selected sensor profile defines one, such as
`Ar | C = 1.7`. `C = N/A` means **no constant factor is available at this
pressure**. In this case no extra correction is applied (the indicated value
is used unchanged); `N/A` does **not** mean the gas-specific actual factor is
one. `C = —` means that a valid pressure is not presently available to decide
which correction applies. Hovering with a mouse shows more detail. This
compact dashboard status does not alter how gas correction is calculated.

Older configurations containing separate `show_gas` and `show_calibration`
visibility flags remain readable: if either was enabled, the combined card
will be enabled. From then on the two compatibility flags are saved with the
same value. Gas selection and CSV recording options are not affected.

## Optional two-point analog-voltage calibration

Each analog channel can optionally correct the reconstructed external input
voltage with an independent two-point linear calibration. The feature is
disabled by default, so existing installations retain the fixed V2.2 divider
conversion unchanged. In **Settings → Channel 1/2 → Analog voltage
calibration**, enable calibration, apply two known reference voltages, capture
the controller's uncalibrated reading with **Capture mean (2 s)**, and enter the
corresponding trusted reference values. The correction is applied after the
differential ADS1115 measurement and 20.0 kΩ / 2.49 kΩ divider reconstruction,
but before the vacuum-gauge or custom-sensor conversion. It does not affect
RS232, RS485, or gauge identification. Calibration values are stored per
channel in `config.json`. Each capture averages distinct fresh ADC snapshots and
reports their sample standard deviation. Capture works independently of gauge
identification. **Reset analog calibration** restores the identity mapping after
Apply. Calibration changes and captures are blocked during recording. Implausibly
large corrections require confirmation; raw input range checks remain independent
of the correction. The calibration timestamp is stored with the channel settings.

## Measurement reliability

RS232 uses the newest complete, checksum-valid frame. A frame expires after
one second without a valid replacement. Parsed sensor faults invalidate the
measurement; the Pirani adjustment warning is displayed separately.

ADC and temperature reads run in background threads. Failed initialization or
reads trigger a new initialization attempt after two seconds. ADC snapshots
expire after one second, temperature snapshots after two seconds. The RS485
worker serializes scans, reads and port cleanup; changing channel mode cancels
obsolete queued work before the UART is reused. Commands already sent cannot be
undone. RS485 display retention, alarm freshness and connection status are separate:

- Display retention is at least 20 seconds. Retained values show **CACHED** and age
  after a failed read or expiry of the freshness window.
- Alarm freshness is max(2 seconds, 8 sample intervals), independently for every
  parameter. A failed read immediately makes that parameter unavailable for limit
  evaluation. Missing-data and device-error alarms follow their own settings.
- Five consecutive failed primary polls disconnect the device and clear its cache.

Cached values remain visible but are not appended as fresh graph points or numeric
CSV measurements. RS485 recordings include primary cache state and age.

Invalid primary values are blank in both recording formats, and invalid graph
segments are interrupted. Recording format and column options are fixed for
each session. A write or flush failure stops recording and displays an error.
Each new CSV has an associated `.metadata.json` sidecar containing channel settings,
calibration and runtime measurement configuration. Export, rename and deletion
include that sidecar. Existing recordings remain readable. Malformed configuration
files fall back to a validated backup or defaults.

## Alarms and cooling

Each channel has **Alarm on missing / invalid measurement**, enabled by default
within the existing master alarm switch. Sound still requires **Play alarm
sound** and an enabled audio/buzzer output. Acknowledgement and dismissal remain
available. The default transition delay is 0.5 seconds, configurable from 0 to
60 seconds. Default limit hysteresis is 2%, configurable from 0 to 50% of the
absolute threshold value. For example, a high alarm at 100 mbar clears below
98 mbar after the transition delay. A zero threshold has no relative hysteresis.
Set both values to zero for immediate, non-hysteretic threshold transitions.

In automatic cooling mode, unavailable or stale temperature data turn the fan
on. It returns to normal hysteresis control when valid temperature readings
resume. Manual fan control remains available.

## Validation and installation

Install the appropriate requirements file before running the tests. The full
suite includes offscreen Qt controller tests using simulated hardware:

```bash
python -m pip install -r requirements-desktop.txt
python -m unittest discover -s tests -v
```

For a Raspberry Pi installation, use `requirements-raspberrypi.txt` instead.
Keep the complete project directory together, including `io_runtime.py` and
the sensor profiles. Existing configuration files remain compatible. Review
alarm options after installation, especially on channels without a sensor.

The software tests do not validate the PCB wiring, actual sensor error telegrams,
RS485 turnaround timing or the physical fan/buzzer outputs. On the target Pi,
check normal readings, unplug/reconnect behavior, automatic cooling on a missing
temperature sensor, and a short CSV recording before unattended measurement.

## Edwards pump monitoring and control on channel 2

Select **Settings → Channel 2 → RS485 device → Protocol → Edwards** and apply.
Use **Automatic scan** or specify the existing pump address manually:

- **0** uses the unaddressed, single-pump message format. This is the pump's
  factory-default communication mode; it is still electrically RS485.
- **1–98** uses the pump's assigned multi-drop node. The controller uses host
  address 0. Discovery tries individual nodes and does not broadcast commands.
- The application monitors and controls one selected pump on channel 2.
  Changing protocol does not send commands to change the pump's interface.

The driver implements the shared Edwards serial command set documented in
**A73501860_A0, published 2025-07-31, sections 4.3–4.9 and Tables 3–11**.
The older **A73501860 Issue B** is consistent for the implemented
commands. The newer manual covers the listed nXDS, nXR and nXL Enhanced models;
this is not a generic driver for every Edwards pump. A pump/firmware may reject
individual objects, and unavailable readings remain explicitly unavailable.
No new pressure-sensor profile is created: this interface reports pump telemetry,
not a vacuum-pressure measurement.

After identification, the Channel 2 dashboard adapts to the Edwards profile.
Primary and secondary value choices are intentionally limited to normal operating
telemetry: motor speed, motor power/current, pump/controller temperature, DC-link
voltage and the standby-speed setpoint. The standby setpoint is the only editable
value card and is marked **SET**. A compact **START/STOP** and
**STANDBY/FULL SPEED** control row can be shown on the main display. Service
counters, run/cycle history, status registers, Auto-run, normal-speed threshold,
service indication, node-address and maintenance/factory-reset actions remain in
**Advanced**. Commands and their results are written as separate `COMMAND`
records in an active CSV recording.

| Operation or setting | Documented command | Values |
| --- | --- | --- |
| Start / stop | `!C802` | 1 / 0 |
| Standby / full speed | `!C803` | 1 / 0 |
| Temporary standby target | `!C805` | 66–100% |
| Stored standby target | `!S805` | 66–100% |
| Normal-speed output threshold | `!S804` | 50–100% of selected speed |
| Auto-run after power-up | `!S806` | 0 disabled, 1 enabled |
| Service indication routing | `!S825` | 0 LED, 1 LED + FAIL, 2 none, 3 FAIL |
| Pump multi-drop node | `!S800` | 0 single pump, 1–98 addressed |
| Tip seal service indicator reset | `!C814 1` | After corresponding maintenance |
| Bearing service indicator reset | `!C815 1` | After corresponding maintenance |
| Factory configuration reset | `!C821 1` | Explicit confirmation |

Changing a standby target does not start the pump or select standby mode. Use
**Standby** to select that target. Temporary settings avoid repeated writes to
non-volatile memory. `?S805` reads the stored setting; the volatile target has
no separate query in the supplied command table. After a temporary change the
command result and actual running frequency provide feedback. Normal-speed
threshold is a status-output threshold, not an additional speed setting.

The Advanced Edwards dialog provides run hours, cycle count, service counters,
status/warning/fault registers, four fault-history entries, firmware and
serial/build information in addition to the infrequent configuration actions.
Status words are decoded from hexadecimal. `?V809` electrical values are scaled
by 0.1. Temperature sentinel `-200` is shown as **Not used**, never as a physical
temperature. Advanced information is read on demand; normal dashboard values and
status continue polling through the shared worker.

Every write is range-checked and matched to its acknowledgement, including
response object and multi-drop source/destination. There are no automatic
write retries. If an acknowledgement is lost, the pump may already have acted;
check its state before issuing the command again. Read-only Edwards queries are
validated and may be retried automatically when a reply is clipped, malformed,
non-ASCII, or missing. This accommodates the very fast reply turnaround observed
on real nXDS hardware with GPIO-controlled RS485 direction. The RS485 driver
switches from transmit to receive immediately after the UART has drained.
Start/stop and configuration writes are never sent on startup, scan, reconnect
or opening a dialog.

## Pfeiffer TC 400 dashboard control

The TC 400 profile exposes a deliberately compact normal dashboard. Selectable
values are limited to actual speed, drive power/current/voltage, key temperatures,
rotation-speed setpoint and standby-speed setpoint. Only the rotation-speed and
standby-speed setpoints are editable value cards and are marked **SET**. Start/Stop
and Standby/Full Speed remain dedicated controls. Heating, venting, sealing gas,
gas mode, run-up configuration, speed switchpoints, operating/service counters
and detailed status values are available through **Pfeiffer Advanced** instead of
cluttering the normal value selectors.

**START** follows the Pfeiffer operating sequence by setting Motor pump P023 and
then Pumping station P010. **STOP** clears P010. Setting P707 offers a choice to
set the value only or to set it and activate rotation-speed setting mode P026.
Error acknowledgement P009 appears as a dashboard action only while an error is
reported. Interface selection, nominal-speed confirmation and RS485-address
writes are intentionally excluded from the dashboard because accidental changes
can interrupt communication or affect pump safety configuration.

All control telegrams use the documented Pfeiffer action `10`, data encoding and
checksum. A control write is sent once and its acknowledgement is validated; a
timeout is not automatically retried.

### Edwards logic-interface wiring

For the nXDS manual **A73501880_L (2026-06-22)**, and the serial manual
**A73501860_A0 Figure 4 (page 18)**, the pump's 15-pin logic connector uses:

| Pump pin | Function for RS485 |
| --- | --- |
| 2 | 0 V control reference |
| 4 | RS485 A− |
| 7 | RS485 B+ |
| 5 linked to 2 | Serial enable |
| 6 linked to 2 | Select RS485 instead of RS232 |
| 14 | Current nXDS manual A73501880_L says link to pin 2 for remote serial control |

There is a documentation discrepancy worth treating explicitly: the current
A73501880_L nXDS manual describes pin 14 as the REMOTE input for parallel **or
serial** control, while A73501860_A0 describes pin 14 as a parallel-control input.
The software cannot resolve a physical wiring difference, so the exact pump
revision/manual must be checked before enabling serial start/stop.

Use the channel-2 RS485 hardware routing/jumpers and a correctly wired adapter.
For the current V2 board and the tested nXDS15i, the verified point-to-point
communication mapping is **controller RJ45 pin 6 (THVD1410 A) to pump DB15 pin 7
(B+)**, and **controller RJ45 pin 7 (THVD1410 B) to pump DB15 pin 4 (A−)**, with
controller RJ45 pin 2 connected to pump DB15 pin 2 (0 V control reference).
This apparent A/B cross-mapping is intentional because A/B labelling conventions
differ between the TI transceiver and the Edwards connector labels. The software
cannot establish the pump's physical enable links. Check the particular pump's
connector drawing before making the cable; the software protocol alone does
not establish pin compatibility for another model.

Serial enable is a physical interlock. Loss of RS485 data or closing this
application does not necessarily deactivate that link or stop the pump. The
software does not issue an automatic stop on shutdown. Error 5 indicates an
invalid command in the present pump state, for example parallel control mode.

Test on the actual pump: identification and readings first, then explicit
start/stop, full/standby, a temporary setpoint, and a short CSV recording.
Protocol tests and simulation cannot verify the real wiring, firmware behavior
or RS485 turnaround timing. Serial receive deadlines are 250 ms. Read-only replies
are protocol-validated and retried when malformed or clipped; command writes
remain single-shot. Request echoes are skipped for reads. A Pfeiffer write is
confirmed by a separate readback because its acknowledgement can match an echo.
Error acknowledgement checks the resulting P303 error state instead of treating
P009 as a persistent setpoint.

## Raspberry Pi RS485 direction control

Hardware RS485 mode uses the BCM2711 UART5 RTS output for deterministic driver-enable timing. Configure Raspberry Pi OS with `dtoverlay=uart5,rs485`. UART5 uses GPIO12/TXD5 and GPIO13/RXD5; GPIO15/RTS5 (physical pin 10) drives the RS485 transceiver DE input. The separate H2 `/RE Mode` jumper selects whether the transceiver `/RE` input is held at GND or linked to DE. The application does not drive a userspace DE GPIO.


## RS485 device compatibility

Pfeiffer TC600/TC750 devices use a dedicated profile. P309 (actual rotation speed
in Hz) is the primary value; default secondary values are P316 power, P310 motor
current and P313 motor voltage. TC400-only P398/P346 are not polled for TC600.
Hardware RTS on UART5 remains required. The application explicitly selects
PySide6 for pyqtgraph and ignores macOS AppleDouble files (`._*`) in sensor folders.

## Updating an existing installation

Keep your existing `config.json`, sensor customizations and recordings when
replacing application files. Configuration migration runs automatically. On the
Pi, update dependencies in the application's virtual environment:

```bash
python -m pip install -r requirements-raspberrypi.txt
```

The ADS1x15 package must be at least 3.0.5 and below 4 for the imported API.


## Analog input smoothing

Each channel independently offers **Off (raw)**, **Fast (0.5 s)**,
**Normal (1 s, default)**, **Smooth (2 s)** and **Very smooth (5 s)**
in Settings > Channel > Measurement. This option is available with an analog
measurement source even if the panel is set to Large value only. The filter uses a three-sample median
against isolated ADC spikes followed by a time-correct exponential filter.
It affects analog gauge and custom-analog voltage conversion only, not RS232,
RS485, nor gauge identification. The unfiltered reconstructed input voltage
is preserved in `raw_sensor_voltage`; the ADC's unfiltered differential voltage
is stored in `adc_voltage` and available in full diagnostic recording.
Normal filtering introduces response delay in the displayed pressure and
therefore also in pressure-based alarms. If alarm response time is critical,
set smoothing to Off or Fast and verify threshold behavior with the real sensor.

## Display and alarms

In hardware mode the application opens maximized within the available screen.
Dual-channel panels use identical horizontal stretch. Auto-scaled graphs include
nearby lower/upper alarm limits. More distant alarm limits are displayed as
border indicators labeled as outside the visible range, to avoid compressing
the pressure curve. The log axis labels include intermediate values in narrow
pressure ranges. Alarm detection still requires the channel alarm and specific
lower/upper limit to be enabled; audible alarms also require **Play alarm
sound** for that channel and at least one global output enabled. Alarm delay
and hysteresis remain effective. Settings are written atomically in a serialized
background worker and flushed at normal application exit.

## Raspberry Pi validation

Before replacing your installed version, make a copy of the existing software
directory and keep its `config.json` and `config.backup.json` files. Never copy
an old `.venv` into a new versioned folder; create a new environment or launch
with the correct environment's `python`. Run `python -m unittest discover -s
tests -v` for regression testing. On the Pi, verify both channels, log-axis
labels, a real simulated safe alarm threshold (not only the test buttons), and
settings persistence before trusting the alarms for unattended monitoring.

## Touchscreen kiosk startup

**Recommended method:** Keep Raspberry Pi OS Desktop installed and run the
Gauge Controller full-screen over it. The desktop and taskbar are hidden by the
controller window; this is not a console-only installation and it is fully
reversible. Do not use `sudo` to start the GUI. Alarm monitoring stops when the
application exits.

1. Keep a backup of the working controller folder and its configuration. Put
   the controller in its **permanent installation folder**. Do not move the folder after
   installing autostart; re-run the installer if you later relocate it.
2. If this is a new copy of the software, create its own `.venv` and install
   `requirements-raspberrypi.txt`. Avoid copying a virtual environment between
   versioned folders, because activation scripts may still point to the previous
   directory. Use a stable directory name for deployment.
3. Test the kiosk start interactively before enabling autostart:

   ```bash
   ./start_controller.sh
   ```

   From the controller, choose **Power > Exit to Desktop**, then confirm. The
   controller finishes any running recording, saves settings, closes hardware
   interfaces and stops software monitoring and alarms.
4. Enable the standard Raspberry Pi OS **boot to desktop with automatic login**
   (`sudo raspi-config`, then the relevant System Options / Boot/Auto Login
   entry for the installed Raspberry Pi OS release). The installer does not
   change this setting automatically.
5. From within the permanent software folder, execute:

   ```bash
   ./.venv/bin/python install_kiosk_autostart.py
   ```

6. Reboot. The Raspberry Pi OS graphical session now launches the Gauge
   Controller in full-screen kiosk mode at login. The desktop stays available
   behind the application. The autostart entry is installed only for the current
   user in `~/.config/autostart/gauge-controller-kiosk.desktop`. A separate
   **Gauge Controller (Desktop mode)** shortcut is added to the applications
   menu for reopening the application in ordinary maximized window mode after
   exiting the kiosk.

**Exit and maintenance:** In **Power**, the large **Shutdown** button is the primary action, while **Restart** and **Cancel** use smaller buttons; **Exit to Desktop** is the final, de-emphasized maintenance action. Selecting **Exit to Desktop** closes the application
without restarting it. Use the normal Raspberry Pi desktop for file management
or software updates. To launch manually in a window, run
`./start_controller.sh --windowed` from the software directory. For emergency
access, switch to a text console using `Ctrl+Alt+F2` (with a connected
keyboard), or use SSH if already enabled and available.

**Disable autostart:** Execute `./.venv/bin/python remove_kiosk_autostart.py`
from the installed folder. This removes only the two user-local entries
created by the installer, not the software, operating system, or configuration.

**Compatibility:** The user-level XDG `.desktop` autostart method is supported
by typical Raspberry Pi OS desktop sessions, including standard labwc sessions
that run `lxsession-xdg-autostart`. If an unusually customized compositor
configuration does not load XDG autostart entries, diagnose the session startup
rather than creating a second autostart entry that could open two controllers.

**Alarm configuration help (removed from the channel settings UI):** An audible
limit alarm requires the channel alarm, the relevant limit, the per-channel
sound setting, and at least one global buzzer/audio output to be enabled.
Test LOW/HIGH verifies the output path but does not test the measured limit
trigger. These conditions are unchanged.

The rarely changed **Measurement mode** (hardware/simulation) setting is under
**Settings > General > Advanced system settings**, collapsed by default. A
measurement-mode change still requires restarting the application.
