"""Status-driven Degas confirmation for continuously reporting RS232 gauges.

The state reflects reports from the gauge, not an elapsed-time assumption.
All times are monotonic seconds supplied by the caller for reproducible tests.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class DegasMonitor:
    state: str = "idle"
    request_time: float = -1.0
    active_since: float = -1.0
    last_sample_time: float = -1.0
    last_received_at: float = -1.0
    notice_until: float = 0.0
    last_reported_degas: bool = False

    CONFIRM_TIMEOUT = 5.0
    LINK_TIMEOUT = 2.0
    NOTICE_SECONDS = 15.0
    NOMINAL_DURATION = 180.0

    def requested(self, enable: bool, now: float) -> None:
        """Call only after the serial write succeeded, not before it."""
        self.state = "requested" if enable else "stopping"
        self.request_time = now
        self.notice_until = 0.0
        # A cached frame received before the command must not confirm it.

    def observe(self, is_degas: bool, sample_time: float, now: float) -> None:
        """Consume a new, valid status frame; ignore reused or stale frames."""
        if sample_time <= self.last_sample_time or sample_time > now or now - sample_time > self.LINK_TIMEOUT:
            self.tick(now)
            return
        self.last_sample_time = sample_time
        self.last_received_at = now
        self.last_reported_degas = bool(is_degas)
        # A gauge status is authoritative only if it was received after the command.
        after_command = self.request_time < 0 or sample_time > self.request_time
        if not after_command:
            self.tick(now)
            return

        if self.state == "requested":
            if is_degas:
                self.state = "active"
                self.active_since = now
        elif self.state == "stopping":
            if not is_degas:
                self._notice("stopped", now)
        elif self.state in ("active", "signal_lost"):
            if is_degas:
                self.state = "active"
            else:
                self._notice("finished", now)
        elif self.state in ("not_confirmed", "stop_unconfirmed", "idle", "finished", "stopped"):
            if is_degas:
                self.state = "active"
                self.active_since = now
            elif self.state == "idle":
                pass

        self.tick(now)

    def tick(self, now: float) -> None:
        if self.state in ("requested", "stopping") and self.request_time >= 0:
            if now - self.request_time >= self.CONFIRM_TIMEOUT:
                self._notice(
                    "not_confirmed" if self.state == "requested" else "stop_unconfirmed", now
                )
        elif self.state == "active" and self.last_received_at >= 0:
            if now - self.last_received_at > self.LINK_TIMEOUT:
                self.state = "signal_lost"
        elif self.state in ("not_confirmed", "stop_unconfirmed", "finished", "stopped"):
            if now >= self.notice_until:
                self.state = "idle"

    def _notice(self, state: str, now: float) -> None:
        self.state = state
        self.notice_until = now + self.NOTICE_SECONDS

    def display(self, now: float) -> tuple[str, str]:
        """Return (label, kind); kind is used for visual treatment."""
        self.tick(now)
        if self.state == "active":
            seconds = max(0, int(self.NOMINAL_DURATION - max(0.0, now - self.active_since)))
            minutes, seconds = divmod(seconds, 60)
            return f"DEGAS ACTIVE ✓  {minutes:02d}:{seconds:02d}", "active"
        return {
            "idle": ("", "idle"),
            "requested": ("DEGAS REQUESTED", "pending"),
            "stopping": ("DEGAS STOP REQUESTED", "pending"),
            "signal_lost": ("DEGAS STATUS UNKNOWN", "warning"),
            "not_confirmed": ("DEGAS NOT CONFIRMED", "warning"),
            "stop_unconfirmed": ("DEGAS STOP NOT CONFIRMED", "warning"),
            "finished": ("DEGAS FINISHED", "complete"),
            "stopped": ("DEGAS STOPPED", "complete"),
        }[self.state]

    def status_text(self, now: float) -> str:
        self.tick(now)
        return {
            "idle": "Inactive (no active Degas reported)",
            "requested": "Requested; awaiting fresh RS232 confirmation",
            "active": "Active, confirmed by RS232 status bits 1:0 = 11",
            "stopping": "Stop requested; awaiting fresh RS232 confirmation",
            "signal_lost": "Unknown: communication lost after active Degas",
            "not_confirmed": "Not confirmed: no Degas status after command",
            "stop_unconfirmed": "Stop not confirmed by RS232",
            "finished": "Finished; RS232 reports Degas inactive",
            "stopped": "Stopped; RS232 reports Degas inactive",
        }[self.state]
