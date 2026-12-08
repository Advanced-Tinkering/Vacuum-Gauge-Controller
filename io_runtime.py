"""Small hardware workers; no Qt or board dependencies."""
from __future__ import annotations

from concurrent.futures import Future
import queue
import threading
import time


class IOWorker:
    """One owner for serial transactions, scans and resource cleanup."""

    def __init__(self, name: str):
        self._queue = queue.Queue()
        self._closed = False
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()

    def submit(self, function, *args):
        if self._closed:
            raise RuntimeError("Hardware worker is closed")
        future = Future()
        self._queue.put((future, function, args))
        return future

    def _run(self):
        while True:
            item = self._queue.get()
            if item is None:
                return
            future, function, args = item
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(function(*args))
            except Exception as exc:
                future.set_exception(exc)

    def close(self, cleanup=None):
        if self._closed:
            return
        if cleanup is not None:
            self.submit(cleanup)
        self._closed = True
        self._queue.put(None)

    def join(self, timeout=1.0):
        self._thread.join(timeout)


class LatestReader:
    """Read periodically without ever making the GUI wait for hardware."""

    def __init__(self, read, cleanup, *, interval=0.1, retry_interval=2.0):
        self._read = read
        self._cleanup = cleanup
        self._interval = interval
        self._retry_interval = retry_interval
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._value = None
        self._timestamp = 0.0
        self._error = "Waiting for hardware"
        self._thread = threading.Thread(target=self._run, name="hardware-reader", daemon=True)
        self._thread.start()

    def _run(self):
        try:
            while not self._stop.is_set():
                try:
                    value = self._read()
                    with self._lock:
                        self._value, self._timestamp, self._error = value, time.monotonic(), ""
                    delay = self._interval
                except Exception as exc:
                    with self._lock:
                        self._value, self._error = None, str(exc)
                    self._cleanup()
                    delay = self._retry_interval
                self._stop.wait(delay)
        finally:
            self._cleanup()

    def get(self, max_age=1.0):
        return self.get_snapshot(max_age)[0]

    def get_snapshot(self, max_age=1.0):
        """Return value and acquisition timestamp under the same lock."""
        with self._lock:
            value, timestamp, error = self._value, self._timestamp, self._error
        if error:
            raise RuntimeError(error)
        if value is None or time.monotonic() - timestamp > max_age:
            raise RuntimeError("Hardware data are stale")
        return value, timestamp

    def close(self):
        self._stop.set()
        self._thread.join(timeout=1.0)
