"""
Run work in the background without depending on infrastructure that may not
exist.

Production currently runs as a single web service with no Redis and no
Celery worker. Queuing to a broker that isn't there doesn't fail fast — it
hangs the request, gets killed, and the work (a paid buyer's ticket email)
never happens. So:

  * Redis configured (REDIS_URL set)  -> queue to Celery, never retrying the
    broker connection; if that fails, fall through to the next option
  * no Redis                          -> run it in a thread in this process,
    right away; the buyer's request returns immediately either way

The scheduler (manage.py run_scheduler) sweeps for anything a thread missed,
so a crash mid-send is caught within minutes.
"""

import logging
import threading

from django.conf import settings
from django.db import close_old_connections

logger = logging.getLogger("nexivo")


def _run(task, args, kwargs, own_thread=True):
    # Only a thread of our own manages its DB connection; inline work shares
    # the caller's connection (and transaction) and must leave it alone.
    if own_thread:
        close_old_connections()
    try:
        return task(*args, **kwargs)
    except Exception as exc:  # a task's own retry raises when called directly
        logger.error("Background %s failed: %s", getattr(task, "name", task), exc)
    finally:
        if own_thread:
            close_old_connections()


def run_in_background(task, *args, **kwargs):
    """Returns how it was dispatched: 'queued', 'inline' or 'thread'."""
    if getattr(settings, "CELERY_ENABLED", False):
        try:
            task.apply_async(args=args, kwargs=kwargs, retry=False)
            return "queued"
        except Exception as exc:
            logger.warning("Queue unavailable for %s (%s) — running here",
                           getattr(task, "name", task), exc)

    if getattr(settings, "BACKGROUND_TASKS_INLINE", False):
        _run(task, args, kwargs, own_thread=False)
        return "inline"

    threading.Thread(target=_run, args=(task, args, kwargs), daemon=True,
                     name=f"bg-{getattr(task, 'name', 'task')}").start()
    return "thread"
