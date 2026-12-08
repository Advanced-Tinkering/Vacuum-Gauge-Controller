from __future__ import annotations

from dataclasses import dataclass
import time


class ChannelMode:
    VACUUM_GAUGE = "vacuum_gauge"
    CUSTOM_ANALOG = "custom_analog"
    RS485_DEVICE = "rs485_device"

    ALL = {
        VACUUM_GAUGE,
        CUSTOM_ANALOG,
        RS485_DEVICE,
    }


def normalize_channel_mode(value: object, channel_index: int) -> str:
    """Normalize persisted channel-mode values while preserving compatibility."""

    mode = str(value or ChannelMode.VACUUM_GAUGE)

    # Compatibility with v56-v64 configs.
    if mode == "pfeiffer_rs485":
        mode = ChannelMode.RS485_DEVICE

    # RS485 is physically available only on channel 2.
    if channel_index == 0 and mode == ChannelMode.RS485_DEVICE:
        return ChannelMode.VACUUM_GAUGE

    if mode not in ChannelMode.ALL:
        return ChannelMode.VACUUM_GAUGE

    return mode


class MeasurementStatus:
    INITIALIZING = "INITIALIZING"
    OK = "OK"
    CACHED = "CACHED"
    ERROR = "ERROR"
    MODE_NOT_SUPPORTED = "MODE_NOT_SUPPORTED"

    AMBIGUOUS_GAUGE_ID = "AMBIGUOUS_GAUGE_ID"
    GAUGE_ID_NOT_FOUND = "GAUGE_ID_NOT_FOUND"
    NO_GAUGE = "NO_GAUGE"
    OUTSIDE_SENSOR_RANGE = "OUTSIDE_SENSOR_RANGE"

    RS232_NOT_SUPPORTED = "RS232_NOT_SUPPORTED"
    RS232_NO_DATA = "RS232_NO_DATA"

    CUSTOM_INPUT_RANGE = "CUSTOM_INPUT_RANGE"

    RS485_NOT_CONNECTED = "RS485_NOT_CONNECTED"
    RS485_NO_PROFILE = "RS485_NO_PROFILE"
    RS485_SCANNING = "RS485_SCANNING"
    RS485_WAITING_DATA = "RS485_WAITING_DATA"


class ConnectionStatus:
    NOT_APPLICABLE = "NOT_APPLICABLE"
    DISCONNECTED = "DISCONNECTED"
    SEARCHING = "SEARCHING"
    CONNECTED = "CONNECTED"
    ERROR = "ERROR"


class AlarmKind:
    LOW = "low"
    HIGH = "high"
    ERROR = "error"

    ALL = {LOW, HIGH, ERROR}


def highest_priority_alarm(kinds: list[str]) -> str | None:
    """Return the most important active alarm without relying on nested ternaries."""

    if AlarmKind.ERROR in kinds:
        return AlarmKind.ERROR
    if AlarmKind.HIGH in kinds:
        return AlarmKind.HIGH
    if AlarmKind.LOW in kinds:
        return AlarmKind.LOW
    return None


class AlarmEventType:
    TRIGGERED = "ALARM_TRIGGERED"
    ACKNOWLEDGED = "ALARM_ACKNOWLEDGED"
    DISMISSED = "ALARM_DISMISSED"
    CLEARED = "ALARM_CLEARED"


@dataclass(frozen=True)
class AlarmCondition:
    kind: str
    text: str


@dataclass(frozen=True)
class AlarmEvent:
    event_type: str
    kind: str
    text: str
    monotonic_s: float


class AlarmRuntime:
    """
    Tracks the lifetime of one alarm condition.

    v70 uses observe() to prepare reliable alarm transitions internally.
    acknowledge() and dismiss() are intentionally available for the upcoming UI
    but are not wired to visible buttons yet.
    """

    def __init__(self) -> None:
        self.condition: AlarmCondition | None = None
        self.acknowledged = False
        self.dismissed = False

    def _event(
        self,
        event_type: str,
        condition: AlarmCondition,
        monotonic_s: float | None,
    ) -> AlarmEvent:
        return AlarmEvent(
            event_type=event_type,
            kind=condition.kind,
            text=condition.text,
            monotonic_s=(
                time.monotonic()
                if monotonic_s is None
                else float(monotonic_s)
            ),
        )

    def observe(
        self,
        kind: str | None,
        text: str,
        *,
        monotonic_s: float | None = None,
    ) -> list[AlarmEvent]:
        """Observe one evaluated alarm cycle and return semantic transitions."""

        next_condition = (
            AlarmCondition(kind, text)
            if kind in AlarmKind.ALL
            else None
        )

        if next_condition == self.condition:
            return []

        events: list[AlarmEvent] = []

        if self.condition is not None:
            events.append(
                self._event(
                    AlarmEventType.CLEARED,
                    self.condition,
                    monotonic_s,
                )
            )

        self.condition = next_condition
        self.acknowledged = False
        self.dismissed = False

        if next_condition is not None:
            events.append(
                self._event(
                    AlarmEventType.TRIGGERED,
                    next_condition,
                    monotonic_s,
                )
            )

        return events

    def acknowledge(
        self,
        *,
        monotonic_s: float | None = None,
    ) -> AlarmEvent | None:
        if self.condition is None or self.acknowledged:
            return None

        self.acknowledged = True
        return self._event(
            AlarmEventType.ACKNOWLEDGED,
            self.condition,
            monotonic_s,
        )

    def dismiss(
        self,
        *,
        monotonic_s: float | None = None,
    ) -> AlarmEvent | None:
        if self.condition is None or self.dismissed:
            return None

        self.dismissed = True
        return self._event(
            AlarmEventType.DISMISSED,
            self.condition,
            monotonic_s,
        )

    @property
    def visible_condition(self) -> AlarmCondition | None:
        if self.dismissed:
            return None
        return self.condition

    @property
    def audible_condition(self) -> AlarmCondition | None:
        if self.dismissed or self.acknowledged:
            return None
        return self.condition


class AlarmDelay:
    """Require a candidate condition to persist before committing a transition."""

    def __init__(self):
        self.candidate = None
        self.since = 0.0
        self.committed = None

    def update(self, condition, delay, now=None):
        now = time.monotonic() if now is None else now
        if condition != self.candidate:
            self.candidate, self.since = condition, now
        if now - self.since >= delay:
            self.committed = condition
        return self.committed
