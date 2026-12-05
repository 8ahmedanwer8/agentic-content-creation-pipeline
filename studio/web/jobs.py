"""Background jobs: agent runs take minutes, so web requests start them here and return at once.

At most `max_workers` agents run at the same time; extra jobs wait in the pool's queue.
One job per idea at a time. Errors are kept per idea so the page can show them.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable

log = logging.getLogger("studio.jobs")


class Busy(RuntimeError):
    pass


class Jobs:
    def __init__(self, max_workers: int = 5):
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="agent")
        self._futures: dict[int, Future] = {}
        self._errors: dict[int, str] = {}
        self._lock = threading.Lock()

    def submit(self, idea_id: int, fn: Callable[[], object]) -> None:
        with self._lock:
            if self.is_running(idea_id):
                raise Busy(f"idea {idea_id} already has a job running")
            self._errors.pop(idea_id, None)
            self._futures[idea_id] = self._pool.submit(self._wrap, idea_id, fn)

    def _wrap(self, idea_id: int, fn: Callable[[], object]) -> None:
        try:
            fn()
        except Exception as e:  # surfaced on the idea page
            log.exception("job for idea %s failed", idea_id)
            self._errors[idea_id] = f"{type(e).__name__}: {e}"

    def is_running(self, idea_id: int) -> bool:
        fut = self._futures.get(idea_id)
        return fut is not None and not fut.done()

    def error(self, idea_id: int) -> str | None:
        return self._errors.get(idea_id)

    def wait_all(self) -> None:
        """For tests: block until every submitted job has finished."""
        for fut in list(self._futures.values()):
            fut.result()
