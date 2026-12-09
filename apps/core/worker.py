"""Background jobs that must run whether or not anybody has a page open.

Every job is idempotent and claims its work with conditional updates, so it is
safe to run several workers at once (a separate `qorgau_worker` process and the
in-process thread of each web process).
"""

import logging
import threading

from django.conf import settings
from django.core.cache import cache
from django.db import close_old_connections
from django.utils import timezone
from django.utils.module_loading import import_string

logger = logging.getLogger("qorgau.worker")

HEARTBEAT_KEY = "qorgau:worker:heartbeat"
_started = False
_start_lock = threading.Lock()


def run_jobs_once() -> dict:
    """Run every job in settings.WORKER_JOBS once; one failing job never stops the others."""
    results = {}
    for path in settings.WORKER_JOBS:
        try:
            results[path] = import_string(path)()
        except Exception:
            logger.exception("Worker job %s failed", path)
            results[path] = "error"
    cache.set(HEARTBEAT_KEY, timezone.now().isoformat(), timeout=None)
    return results


def last_heartbeat() -> str | None:
    return cache.get(HEARTBEAT_KEY)


def run_forever(interval: float, stop: threading.Event | None = None) -> None:
    stop = stop or threading.Event()
    while not stop.is_set():
        try:
            run_jobs_once()
        finally:
            close_old_connections()
        stop.wait(interval)


def ensure_started() -> None:
    """Start the in-process worker thread once per process (local demo without a separate worker)."""
    global _started
    if _started or not settings.RUN_WORKER_IN_PROCESS:
        return
    with _start_lock:
        if _started:
            return
        _started = True
        thread = threading.Thread(
            target=run_forever, args=(settings.WORKER_INTERVAL_SECONDS,), name="qorgau-worker", daemon=True
        )
        thread.start()
        logger.info("In-process background worker started (every %ss)", settings.WORKER_INTERVAL_SECONDS)


class InProcessWorkerMiddleware:
    """Starts the worker thread on the first request of a web process."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        ensure_started()
        return self.get_response(request)


