"""
Scheduler entry points for the organiser finder.

Searching opens many web pages and can take a few minutes, so it runs in its
own background thread: the scheduler's payment sweep (every 2 minutes) is
never held up waiting for it.
"""
import logging
import threading

from django.conf import settings
from django.db import close_old_connections

logger = logging.getLogger("nexivo.scout")
_running = threading.Lock()


def _search(n):
    try:
        from scout.finder import run
        logger.info("Organiser finder: %s", run(n_queries=n))
    except Exception:
        logger.exception("Organiser finder failed")
    finally:
        close_old_connections()
        _running.release()


def start_search(n=None):
    """Start a search in the background. False if one is already running."""
    if not _running.acquire(blocking=False):
        return False
    n = n or int(getattr(settings, "SCOUT_SEARCHES_PER_RUN", 4))
    threading.Thread(target=_search, args=(n,), daemon=True, name="scout-search").start()
    return True


def find(first_run=False):
    if not getattr(settings, "SCOUT_ENABLED", True):
        return "off"
    return "search started" if start_search() else "search already running"


def send(first_run=False):
    from scout.outreach import send_due
    return send_due()


def sync(first_run=False):
    from scout.outreach import sync_replies
    return sync_replies()
