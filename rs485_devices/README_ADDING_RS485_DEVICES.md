# Adding RS485 device profiles

The Gauge Controller UI treats channel 2 as a generic **RS485 device** mode.

RS485 defines the electrical interface, not the application protocol. A device
profile therefore needs a matching protocol driver in the software.

The first built-in driver is the **Pfeiffer Vacuum protocol** used by
the included TC400 profile. Additional manufacturers or protocols can be added
later without changing the channel-mode concept.

Each profile should identify its protocol explicitly, for example:

```json
{
  "key": "TC400",
  "protocol": "pfeiffer_vacuum"
}
```

Only parameters documented for the specific device should be added to a
profile. Do not assume that parameter numbers are identical across unrelated
RS485 protocols.
