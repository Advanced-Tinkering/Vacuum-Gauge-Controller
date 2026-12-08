"""Serialized, atomic background settings persistence.

Only the writer worker touches config files. close() flushes before application exit.
"""
from __future__ import annotations

import copy
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
import logging

from config_io import atomic_write_json

LOG = logging.getLogger(__name__)


class SettingsWriter:
    def __init__(self, path: Path, backup_path: Path):
        self.path, self.backup_path = Path(path), Path(backup_path)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="config-io")
        self.pending: list[Future] = []
        self.closed = False

    @staticmethod
    def _write(path, backup_path, snapshot):
        atomic_write_json(path, snapshot, backup_path=backup_path)

    def save(self, data: dict) -> None:
        if self.closed:
            raise RuntimeError("Settings writer already closed")
        snapshot = copy.deepcopy(data)
        # Serial writer preserves ordering; an old write cannot finish after a new one.
        future = self.executor.submit(self._write, self.path, self.backup_path, snapshot)
        future.add_done_callback(self._finished)
        self.pending.append(future)
        self.pending = [f for f in self.pending if not f.done()]

    @staticmethod
    def _finished(future):
        try:
            future.result()
        except Exception:
            LOG.exception("Could not write config.json or its backup")

    def close(self) -> None:
        self.closed = True
        self.executor.shutdown(wait=True)
        for future in self.pending:
            future.result()  # propagate write failures during shutdown
        self.pending.clear()
