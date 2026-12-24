"""
Start Nexivo's scheduled jobs from inside the web app.

The Dockerfile starts `manage.py run_scheduler` next to Gunicorn, but a start
command set on the host replaces the Dockerfile's command, and then nothing
releases unpaid reservations, re-checks payments with Paystack or re-sends
missing tickets. So the web process starts the scheduler itself.

Exactly one copy runs: whoever holds a Postgres advisory lock (on its own
connection, kept for the life of the process) is the scheduler; every other
worker, and the Dockerfile's process if it runs, waits and takes over only if
the holder goes away.
"""

import logging
import os
import threading
import time

logger = logging.getLogger("nexivo.scheduler")

LOCK_KEY = 727275
_started = False


def _lock_connection():
    from django.db import connections
    conn = connections.create_connection("default")   # not managed by request cleanup
    conn.ensure_connection()
    return conn


def try_become_scheduler():
    """Return a connection holding the scheduler lock, or None."""
    conn = _lock_connection()
    with conn.cursor() as c:
        c.execute("SELECT pg_try_advisory_lock(%s)", [LOCK_KEY])
        got = c.fetchone()[0]
    if got:
        return conn
    conn.close()
    return None


def _loop():
    from notifications.management.commands.run_scheduler import Command
    while True:
        try:
            held = try_become_scheduler()
            if held:
                logger.info("This process is running the scheduled jobs.")
                try:
                    Command().handle(once=False, _boot=True)
                finally:
                    held.close()
        except Exception:
            logger.exception("Scheduler stopped; retrying in a minute")
        time.sleep(60)


def start():
    """Start the scheduler thread once per process (no-op where it can't or shouldn't run)."""
    global _started
    if _started:
        return
    _started = True
    from django.conf import settings
    from django.db import connection
    if (os.environ.get("NEXIVO_SKIP_SCHEDULER") or getattr(settings, "CELERY_ENABLED", False)
            or connection.vendor != "postgresql"):
        return
    threading.Thread(target=_loop, name="nexivo-scheduler", daemon=True).start()
