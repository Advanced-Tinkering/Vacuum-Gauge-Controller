"""Edwards serial protocol support for pumps covered by A73501860.

The implementation follows the Edwards A73501860 serial communications manual.
Discovery and polling are read-only. Writes are explicit, allowlisted, range checked,
addressed and acknowledged. Write commands are never retried automatically because a
missing acknowledgement leaves the physical pump state unknown.
"""
from __future__ import annotations

import re
import time

PROTOCOL = "edwards_serial"
ERRORS = {
    0: "No error",
    1: "Invalid command for object ID",
    2: "Invalid query/command",
    3: "Missing parameter",
    4: "Parameter out of range",
    5: "Invalid command in current state (check serial enable and control mode)",
}

# Application parameter -> query, returned field, scale, human name, unit.
# Application-only numbers above 899 are used where one Edwards object returns several
# useful values. S-objects 804/805/806/825 are exposed as readable dashboard values as
# well as explicit controls.
PARAMETERS = {
    802: ("V802", 0, 1, "Motor frequency", "Hz"),
    902: ("V802", 0, 60, "Motor speed", "rpm"),
    829: ("V802", 1, 1, "System status 1", ""),
    830: ("V802", 2, 1, "System status 2", ""),
    828: ("V802", 3, 1, "Warning register", ""),
    827: ("V802", 4, 1, "Fault register", ""),
    808: ("V808", 0, 1, "Pump temperature", "°C"),
    908: ("V808", 1, 1, "Controller temperature", "°C"),
    809: ("V809", 0, 0.1, "DC link voltage", "V"),
    909: ("V809", 1, 0.1, "Motor current", "A"),
    919: ("V809", 2, 0.1, "Motor power", "W"),
    810: ("V810", 0, 1, "Pump run time", "h"),
    811: ("V811", 0, 1, "Start/stop cycles", "cycles"),
    813: ("V813", 0, 1, "Controller run time", "h"),
    913: ("V813", 1, 1, "Controller service remaining", "h"),
    814: ("V814", 0, 1, "Run time since tip seal service", "h"),
    914: ("V814", 1, 1, "Tip seal service remaining", "h"),
    815: ("V815", 0, 1, "Run time since bearing service", "h"),
    915: ("V815", 1, 1, "Bearing service remaining", "h"),
    826: ("V826", 0, 1, "Service register", ""),
    804: ("S804", 0, 1, "Normal-speed threshold", "%"),
    805: ("S805", 0, 1, "Standby speed setpoint", "%"),
    806: ("S806", 0, 1, "Auto-run", ""),
    825: ("S825", 0, 1, "Service indication mode", ""),
}

WRITE_RANGES = {
    "C802": (0, 1),
    "C803": (0, 1),
    "C805": (66, 100),
    "S804": (50, 100),
    "S805": (66, 100),
    "S806": (0, 1),
    "S825": (0, 3),
    "S800": (0, 98),
    "C814": (1, 1),
    "C815": (1, 1),
    "C821": (1, 1),
}

READ_OBJECTS = {
    "S0", "S800", "S801", "S804", "S805", "S806", "S820", "S822",
    "S823", "S825", "S835", "V802", "V808", "V809", "V810", "V811",
    "V813", "V814", "V815", "V816", "V817", "V818", "V819", "V826",
}

# Values/ranges explicitly documented by A73501860. Hexadecimal status words are
# checked separately as 16-bit words. The -200 temperature sentinel is handled below.
DECIMAL_FIELD_RANGES = {
    "S800": [(0, 98)],
    "S804": [(50, 100)],
    "S805": [(66, 100)],
    "S806": [(0, 1)],
    "S825": [(0, 3)],
    "V802": [(0, 255), None, None, None, None],
    "V808": [(0, 150), (0, 150)],
    "V809": [(0, 5000), (-300, 300), (-15000, 15000)],
    "V810": [(0, 99999)],
    "V811": [(0, 99999)],
    "V813": [(0, 99999), (0, 99999)],
    "V814": [(0, 99999), (0, 99999)],
    "V815": [(0, 99999), (0, 99999)],
    "V816": [(0, 99999), None, None, None, None],
    "V817": [(0, 99999), None, None, None, None],
    "V818": [(0, 99999), None, None, None, None],
    "V819": [(0, 99999), None, None, None, None],
}

# A73501860 covers these explicitly listed families/models. Generic family identity
# strings are retained because the manual itself gives "nXDS" as a pump-type example.
_SUPPORTED_IDENTITIES = {
    "nxds", "nxr", "nxl", "nxri", "nxli",
    "nxds6i", "nxds10i", "nxds15i", "nxds20i",
    "nxds6ic", "nxds10ic", "nxds15ic", "nxds20ic",
    "nxds6ir", "nxds10ir", "nxds15ir", "nxds20ir",
    "nxr30i", "nxr40i", "nxr60i", "nxr90i", "nxr120i",
    "nxl110i", "nxl200i", "nxl110id",
}

STATUS1 = {
    0: "Decelerating", 1: "Accelerating/running", 2: "Standby active",
    3: "Normal speed", 4: "Above ramp speed", 5: "Above overload speed",
    10: "Serial enable active",
}
STATUS2 = {
    0: "Power limit active", 1: "Acceleration limited by link voltage",
    2: "Deceleration limited by link voltage", 4: "Service due", 6: "Warning",
    7: "Fault",
}
WARNINGS = {
    1: "Low controller temperature", 6: "Controller temperature limiting current",
    10: "High controller temperature", 15: "Self-test warning",
}
FAULTS = {
    1: "Overvoltage", 2: "Overcurrent", 3: "Controller overtemperature",
    4: "Controller temperature sensor failure", 5: "Power stage fault",
    8: "Hardware fault latch", 9: "EEPROM fault", 11: "Parameter set missing",
    12: "Self-test fault", 13: "Serial-enable interlock", 14: "Overload timeout",
    15: "Acceleration timeout",
}
SERVICE = {
    0: "Tip seal service due", 1: "Bearing service due",
    3: "Controller service due", 7: "Service due",
}


def _normalize_identity(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower().replace("enhanced", ""))


def supported_pump_identity(name: str) -> bool:
    """Return True only for A73501860-listed families/models, not arbitrary prefixes."""
    return _normalize_identity(name) in _SUPPORTED_IDENTITIES


def parameter_query(parameter: int) -> str | None:
    meta = PARAMETERS.get(int(parameter))
    return meta[0] if meta else None


def flags(word, mapping):
    return [
        mapping.get(bit, f"Unknown/reserved bit {bit}")
        for bit in range(16)
        if int(word) & (1 << bit)
    ]


def fault_text(word: int | str | None) -> str:
    try:
        value = int(word or 0)
    except (TypeError, ValueError):
        return str(word or "Unknown fault")
    if value == 0:
        return "No fault"
    return "; ".join(flags(value, FAULTS)) or f"Fault register 0x{value:04X}"


def status_text(values, *, fresh=True):
    """Describe three diagnostic bits explicitly and then show detailed flags.

    Only a recent, validated V802 frame can establish that a bit is inactive.
    Missing or stale data must never be displayed as a reassuring "inactive".
    """
    if not fresh or not all(p in values for p in (829, 830, 828, 827)):
        return (
            "Power limit active (system status 2, bit 0): UNAVAILABLE\n"
            "Standby active (system status 1, bit 2): UNAVAILABLE\n"
            "Controller temperature limiting current (warning register, bit 6): UNAVAILABLE\n"
            "Current V802 pump status unavailable or stale"
        )
    one, two, warning, fault = (int(values[p]) for p in (829, 830, 828, 827))
    indicator = lambda word, bit: "ACTIVE" if word & (1 << bit) else "INACTIVE"
    lines = [
        f"Power limit active (system status 2, bit 0): {indicator(two, 0)}",
        f"Standby active (system status 1, bit 2): {indicator(one, 2)}",
        f"Controller temperature limiting current (warning register, bit 6): {indicator(warning, 6)}",
        "",
        (f"Raw V802 registers: status 1 = 0x{one:04X}, status 2 = 0x{two:04X}, "
         f"warnings = 0x{warning:04X}, faults = 0x{fault:04X}"),
        "",
    ]
    mode = ((one >> 13) & 1) * 4 + ((one >> 7) & 1) * 2 + ((one >> 6) & 1)
    lines.append("Control: " + {0: "none", 1: "serial", 2: "parallel", 3: "manual"}.get(mode, "reserved"))
    motion = "Decelerating" if one & 1 else "Accelerating/running" if one & 2 else "Stopped"
    details = flags(one & ~0x20C3, STATUS1)
    lines += [
        "State: " + motion + (", " + ", ".join(details) if details else ""),
        "Status: " + (", ".join(flags(two, STATUS2)) or "No flags"),
        "Warnings: " + (", ".join(flags(warning, WARNINGS)) or "None"),
        "Faults: " + (", ".join(flags(fault, FAULTS)) or "None"),
    ]
    if 826 in values:
        lines.append("Service: " + (", ".join(flags(int(values[826]), SERVICE)) or "Not due"))
    return "\n".join(lines)


def _validate_decimal_range(obj: str, field: int, number: int | None) -> None:
    if number is None:
        return
    ranges = DECIMAL_FIELD_RANGES.get(obj)
    if ranges is None or field >= len(ranges) or ranges[field] is None:
        return
    low, high = ranges[field]
    if not low <= number <= high:
        raise ValueError(f"{obj}: field {field + 1} outside documented range {low}–{high}")


def decode_query(obj, data):
    parts = data.split(";")
    if obj in {"S801", "S0"}:
        if len(parts) != 3 or not parts[0].strip() or not re.fullmatch(r"\d{1,3}", parts[2]):
            raise ValueError("Malformed pump identification")
        if not 1 <= int(parts[2]) <= 255:
            raise ValueError("Invalid nominal frequency")
        return [parts[0].strip(), parts[1].strip(), int(parts[2])]
    if obj in {"S820", "S822", "S823", "S835"}:
        if not data.strip():
            raise ValueError("Empty identification response")
        return data
    count = {
        "V802": 5, "V808": 2, "V809": 3, "V813": 2, "V814": 2,
        "V815": 2, "V816": 5, "V817": 5, "V818": 5, "V819": 5,
    }.get(obj, 1)
    if len(parts) != count:
        raise ValueError(f"{obj}: expected {count} fields, received {len(parts)}")
    result = []
    for i, value in enumerate(parts):
        is_hex = obj == "V826" or (obj in {"V802", "V816", "V817", "V818", "V819"} and i > 0)
        if not re.fullmatch(r"[0-9A-Fa-f]{4}" if is_hex else r"-?\d{1,5}", value):
            raise ValueError(f"Malformed {obj} field {i + 1}")
        number = int(value, 16 if is_hex else 10)
        if obj == "V808" and number == -200:
            number = None  # Explicit 'not used' sentinel, never a temperature.
        elif not is_hex:
            _validate_decimal_range(obj, i, number)
        result.append(number)
    return result


class EdwardsSerial:
    def __init__(self, exchange, simulation=False):
        self.exchange = exchange
        self.simulation = simulation
        self.sim_node = 0
        self.sim_settings = {"S800": 0, "S804": 80, "S805": 70, "S806": 0, "S825": 0}
        self.sim_running = False
        self.sim_standby = False
        self.sim_speed = 70
        self.sim_fault = 0
        self.sim_warning = 0

    @staticmethod
    def request(address, obj, value=None):
        if isinstance(address, bool) or not isinstance(address, int) or not 0 <= address <= 98:
            raise ValueError("Edwards address must be 0 (single pump) or 1–98 (multi-drop)")
        if value is None:
            if obj not in READ_OBJECTS:
                raise ValueError("Unsupported Edwards query")
            body = f"?{obj}\r"
        else:
            if obj not in WRITE_RANGES or isinstance(value, bool) or not isinstance(value, int):
                raise ValueError("Unsupported Edwards command/value")
            low, high = WRITE_RANGES[obj]
            if not low <= value <= high:
                raise ValueError(f"{obj}: value must be {low}–{high}")
            body = f"!{obj} {value}\r"
        # Host address 0, pump addresses 1-98. Never use wildcard writes.
        return (f"#{address}:0" + body if address else body).encode("ascii")

    @staticmethod
    def response(raw, address, obj, write=False):
        text = raw.decode("ascii") if isinstance(raw, bytes) else raw
        if not text or not text.endswith("\r") or len(text) > 80:
            raise ValueError("Incomplete or oversized Edwards reply")
        text = text[:-1]
        if address:
            match = re.fullmatch(r"#(\d{1,2}):(\d{1,2})(.*)", text)
            if not match or int(match[1]) != 0 or int(match[2]) != address:
                raise ValueError("Edwards reply address mismatch")
            text = match[3]
        reply_obj = "S801" if obj == "S0" else obj
        match = re.fullmatch(r"([=*])" + reply_obj + r" (.+)", text)
        if not match:
            raise ValueError("Edwards reply object/format mismatch")
        if match[1] == "*":
            if not re.fullmatch(r"\d+", match[2]):
                raise ValueError("Invalid Edwards error code")
            code = int(match[2])
            if code:
                raise ValueError(f"Edwards error {code}: {ERRORS.get(code, 'Unknown error')}")
            if not write:
                raise ValueError("Query acknowledged but no data returned")
            return None
        if write:
            raise ValueError("Expected command acknowledgement")
        return decode_query(reply_obj, match[2])

    def query(self, address, obj, attempts=5):
        """Run a read-only Edwards query with validation-aware retries.

        Real nXDS hardware can start its reply immediately after the request. On a
        Raspberry Pi half-duplex path, turnaround timing and scheduler jitter can
        occasionally clip the first reply bytes. Queries are safe to repeat, so retry
        only when the received frame is missing, non-ASCII or fails protocol
        validation. Writes deliberately remain single-shot.
        """
        request = self.request(address, obj)
        if self.simulation:
            return self.response(self._simulate(address, obj), address, obj)

        attempts = max(1, int(attempts))
        last_exc = None
        for attempt in range(attempts):
            try:
                raw = self.exchange(request)
                return self.response(raw, address, obj)
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    time.sleep(0.010)
        if last_exc is not None:
            raise last_exc
        raise RuntimeError("Edwards query failed")

    def write(self, address, obj, value):
        request = self.request(address, obj, value)
        try:
            raw = self._simulate(address, obj, value) if self.simulation else self.exchange(request)
            self.response(raw, address, obj, write=True)
        except Exception as exc:
            # No automatic resend, including on timeout: the pump may have acted.
            raise RuntimeError(f"Command not confirmed; check pump state. {exc}") from exc
        return "Pump acknowledged command"

    def probe(self, address, attempts=5):
        try:
            identity = self.query(address, "S801", attempts=attempts)
            if not supported_pump_identity(identity[0]):
                return False, f"Unsupported Edwards identity: {identity[0]}"
            return True, identity[0]
        except Exception as exc:
            return False, str(exc)

    def scan(self, preferred=None, cancel=None):
        addresses = list(dict.fromkeys([
            a for a in (preferred, 0, *range(1, 99))
            if a is not None and 0 <= a <= 98
        ]))
        for address in addresses:
            if cancel is not None and cancel.is_set():
                return None, "Cancelled"
            # The factory-default node 0 and an explicitly preferred node get
            # several attempts because real nXDS replies can occasionally lose
            # leading bytes at the GPIO-controlled TX/RX turnaround. Other
            # addresses are probed once so a full 1-98 scan stays responsive.
            robust_probe = address == 0 or (preferred is not None and address == preferred)
            ok, name = self.probe(address, attempts=5 if robust_probe else 1)
            if ok:
                return address, name
        return None, "No supported Edwards pump found"

    def read_parameters(self, address, parameters):
        queries = dict.fromkeys([
            "V802",
            *(PARAMETERS[p][0] for p in parameters if p in PARAMETERS),
        ])
        result = []
        for obj in queries:
            try:
                fields = self.query(address, obj)
                timestamp = time.monotonic()
                for parameter, (query, field, scale, _, _) in PARAMETERS.items():
                    if query == obj:
                        value = fields[field]
                        result.append((
                            parameter,
                            value is not None,
                            value * scale if value is not None else "Not used by this pump",
                            timestamp,
                        ))
            except Exception as exc:
                for parameter, (query, *_) in PARAMETERS.items():
                    if query == obj:
                        result.append((parameter, False, str(exc), time.monotonic()))
        return result

    def _simulate(self, address, obj, value=None):
        if address != self.sim_node:
            return b""
        prefix = f"#0:{address}" if address else ""
        if value is not None:
            if obj.startswith("S"):
                self.sim_settings[obj] = value
            if obj == "C802":
                self.sim_running = bool(value)
            if obj == "C803":
                self.sim_standby = bool(value)
            if obj in {"S805", "C805"}:
                self.sim_speed = value
            if obj == "S800":
                self.sim_node = value
            if obj == "C821":
                self.sim_node = 0
                self.sim_settings = {"S800": 0, "S804": 80, "S805": 70, "S806": 0, "S825": 0}
                self.sim_speed = 70
            return f"{prefix}*{obj} 0\r".encode()
        one = 0x440 | (0xA if self.sim_running else 0) | (4 if self.sim_standby else 0)
        two = (128 if self.sim_fault else 0) | (64 if self.sim_warning else 0)
        frequency = round(30 * (self.sim_speed / 100 if self.sim_standby else 1)) if self.sim_running else 0
        data = {
            "S801": "nXDS15i;D12345678 A;30",
            "S0": "nXDS15i;D12345678 A;30",
            "V802": f"{frequency};{one:04X};{two:04X};{self.sim_warning:04X};{self.sim_fault:04X}",
            "V808": "-200;42",
            "V809": "3250;12;2350",
            "V810": "1200",
            "V811": "80",
            "V813": "1300;20000",
            "V814": "200;7800",
            "V815": "1200;38800",
            "V826": "0000",
            "S820": "D12345679 A",
            "S822": "D12345680 A",
            "S823": "D12345681 A",
            "S835": "123456789;234567890;345678901;nXDS15i",
        }
        for key in ("V816", "V817", "V818", "V819"):
            data[key] = "1000;0442;0080;0000;0002"
        data.update({key: str(setting) for key, setting in self.sim_settings.items()})
        return f"{prefix}={'S801' if obj == 'S0' else obj} {data[obj]}\r".encode()
