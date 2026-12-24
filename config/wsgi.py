"""
WSGI config for config project.

It exposes the WSGI callable as a module-level variable named ``application``.
"""

import logging
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

application = get_wsgi_application()


def _apply_migrations():
    """
    Bring the database up to date before serving any request.

    The Dockerfile runs `migrate` first, but a start command set on the host
    (e.g. in Render's dashboard) replaces the Dockerfile's, and then new
    columns never get created and pages that use them crash. Running it here
    makes every start safe however the app is launched. A Postgres advisory
    lock lets only one worker migrate at a time; the rest see nothing to do.
    """
    log = logging.getLogger("nexivo.startup")
    if os.environ.get("NEXIVO_SKIP_STARTUP_MIGRATE"):
        return
    try:
        from django.core.management import call_command
        from django.db import connection

        lock = connection.vendor == "postgresql"
        if lock:
            with connection.cursor() as c:
                c.execute("SELECT pg_advisory_lock(727274)")
        try:
            call_command("migrate", interactive=False, verbosity=0)
        finally:
            if lock:
                with connection.cursor() as c:
                    c.execute("SELECT pg_advisory_unlock(727274)")
        log.info("Startup migrate: database is up to date.")
    except Exception:
        log.exception("Startup migrate failed")
    finally:
        try:
            from django.db import close_old_connections
            close_old_connections()
        except Exception:
            pass


_apply_migrations()

# Background jobs (release unpaid reservations, re-check payments, resend
# missing tickets). See core/scheduler_boot.py.
try:
    from core.scheduler_boot import start as _start_scheduler
    _start_scheduler()
except Exception:
    logging.getLogger("nexivo.startup").exception("Could not start the scheduler")
