"""Single local worker thread; no per-task threads and no external queue."""

from __future__ import annotations

import logging
import queue
import threading
from typing import Any

LOGGER = logging.getLogger(__name__)


class LocalWorker:
    def __init__(self, run_service: Any) -> None:
        self.run_service = run_service
        self._queue: queue.Queue[tuple[str, str] | None] = queue.Queue()
        self._lock = threading.Lock()
        self._queued: set[str] = set()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop, name="translation-audit-worker", daemon=True
            )
            self._thread.start()

    def stop(self, timeout: float = 15.0) -> None:
        self._stop.set()
        self._queue.put(None)
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)
        self._thread = None

    def enqueue(self, project_id: str, run_id: str) -> bool:
        with self._lock:
            if run_id in self._queued:
                return False
            self._queued.add(run_id)
        self._queue.put((project_id, run_id))
        return True

    def _loop(self) -> None:
        while not self._stop.is_set():
            item = self._queue.get()
            try:
                if item is None:
                    return
                project_id, run_id = item
                try:
                    self.run_service.execute_run(project_id, run_id)
                except Exception:
                    LOGGER.exception("local worker failed while executing run")
            finally:
                if item is not None:
                    with self._lock:
                        self._queued.discard(item[1])
                self._queue.task_done()

    def pending_count(self) -> int:
        with self._lock:
            return len(self._queued)


__all__ = ["LocalWorker"]
