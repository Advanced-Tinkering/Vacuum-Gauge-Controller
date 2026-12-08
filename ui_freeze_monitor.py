"""Low-overhead GUI responsiveness diagnostics using only Python's standard library.

The Qt thread calls heartbeat(). A daemon thread checks for long periods in
which no heartbeat can run, then writes all Python thread stacks to a local
log. No Qt objects are touched from the worker thread.
"""
from __future__ import annotations

from datetime import datetime
import faulthandler
from pathlib import Path
import threading
import time


class UiFreezeMonitor:
    def __init__(self, log_path: Path, *, timeout_s: float = 7.0) -> None:
        if timeout_s <= 0:
            raise ValueError("timeout_s must be positive")
        self.log_path = Path(log_path)
        self.timeout_s = float(timeout_s)
        self._last_heartbeat = time.monotonic()
        self._last_modal = "None"
        self._stalled = False
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def heartbeat(self, modal_description: str = "None") -> None:
        """Call from the Qt GUI thread only, periodically (e.g. every 500 ms)."""
        with self._lock:
            self._last_heartbeat = time.monotonic()
            self._last_modal = str(modal_description)
            self._stalled = False

    def start(self) -> None:
        if self._thread is not None:
            return
        self._last_heartbeat = time.monotonic()
        self._thread = threading.Thread(
            target=self._run, name="gauge-ui-freeze-monitor", daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        # Never join the worker from the main Qt event loop: the worker is
        # daemonized and finishes independently.

    def _run(self) -> None:
        while not self._stop.wait(1.0):
            self.check_once()

    def check_once(self, now: float | None = None) -> bool:
        """Capture one stalled GUI stack, at most once per stalled period."""
        if now is None:
            now = time.monotonic()
        with self._lock:
            elapsed = now - self._last_heartbeat
            if elapsed < self.timeout_s or self._stalled or self._stop.is_set():
                return False
            self._stalled = True
            modal = self._last_modal

        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as stream:
                stream.write(
                    f"\n=== Unresponsive Qt event loop at "
                    f"{datetime.now().astimezone().isoformat(timespec='seconds')} "
                    f"(no heartbeat for {elapsed:.1f} s) ===\n"
                    f"Last active modal dialog: {modal}\n"
                )
                stream.flush()
                faulthandler.dump_traceback(file=stream, all_threads=True)
                stream.write("=== End of thread stacks ===\n")
        except OSError:
            # Diagnostics must never cause the measurement application to exit.
            pass
        return True
