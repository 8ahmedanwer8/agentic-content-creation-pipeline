"""Background jobs: agent runs take minutes, so web requests start them here and return at once.

At most `max_workers` agents run at the same time; extra jobs wait in the pool's queue.
One job per idea at a time. Errors are kept per idea so the page can show them.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable, Hashable

log = logging.getLogger("studio.jobs")


class Busy(RuntimeError):
    pass


class Jobs:
    def __init__(self, max_workers: int = 5):
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="agent")
        self._futures: dict[Hashable, Future] = {}
        self._errors: dict[Hashable, str] = {}
        self._lock = threading.Lock()

    def submit(self, key: Hashable, fn: Callable[[], object]) -> None:
        with self._lock:
            if self.is_running(key):
                raise Busy(f"job {key!r} is already running")
            self._errors.pop(key, None)
            self._futures[key] = self._pool.submit(self._wrap, key, fn)

    def _wrap(self, key: Hashable, fn: Callable[[], object]) -> None:
        try:
            fn()
        except Exception as e:  # surfaced in the web UI
            log.exception("job %r failed", key)
            self._errors[key] = f"{type(e).__name__}: {e}"

    def is_running(self, key: Hashable) -> bool:
        fut = self._futures.get(key)
        return fut is not None and not fut.done()

    def error(self, key: Hashable) -> str | None:
        return self._errors.get(key)

    def wait_all(self) -> None:
        """For tests: block until every submitted job has finished."""
        for fut in list(self._futures.values()):
            fut.result()
