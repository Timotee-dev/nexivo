"""
The site's automatic jobs, for when there is no Celery beat/worker.

Production is a single web service: no Redis, no worker, no beat. So none of
the scheduled jobs ever ran — including the one that asks Paystack about
payments still marked pending. This runs them from one small process started
next to the web server (see Dockerfile).

Only jobs that are safe to repeat are here; each one locks its rows and
skips work already done:
  * check pending payments with Paystack, confirm the ones it says are paid
  * release ticket reservations that expired unpaid
  * send ticket emails that never went out
  * ask Brevo whether upcoming buyers really got theirs; resend if not
  * send hosts their results summary

Deliberately NOT here: event reminders (not yet idempotent — would email a
buyer repeatedly) and payouts (moves money; needs its own review).
"""

import logging
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

logger = logging.getLogger("nexivo")


def _sweep_payments(first_run):
    from config.celery import sweep_unconfirmed_payments_task
    # On boot, look back a week: payments made while nothing was checking.
    return sweep_unconfirmed_payments_task(hours=168 if first_run else 24)


def _expire_reservations(first_run):
    from bookings.services import expire_stale_bookings
    return f"expired {expire_stale_bookings()}"


def _missing_tickets(first_run):
    from django.core.management import call_command
    from io import StringIO
    out = StringIO()
    call_command("send_missing_tickets", stdout=out)
    return out.getvalue().strip().splitlines()[-1]


def _verify_with_brevo(first_run):
    from django.core.management import call_command
    from io import StringIO
    out = StringIO()
    call_command("resend_unverified_tickets", stdout=out)
    return out.getvalue().strip().splitlines()[-1]


def _host_results(first_run):
    from notifications.tasks import send_host_event_results_task
    return f"results sent {send_host_event_results_task()}"


def _autopilot_health(first_run):
    from autopilot.jobs import daily_health
    return daily_health()


def _autopilot_followups(first_run):
    from autopilot.jobs import host_followups
    return host_followups()


def _autopilot_payouts(first_run):
    from autopilot.jobs import payout_watchdog
    return payout_watchdog()


def _scout_find(first_run):
    from scout.jobs import find
    return find(first_run)


def _scout_send(first_run):
    from scout.jobs import send
    return send(first_run)


def _scout_sync(first_run):
    from scout.jobs import sync
    return sync(first_run)


# (name, every N seconds, job). Payments are checked before reservations are
# released, so a paid booking is confirmed rather than expired.
JOBS = [
    ("sweep-payments", 120, _sweep_payments),
    ("expire-reservations", 120, _expire_reservations),
    ("missing-tickets", 300, _missing_tickets),
    # Asks Brevo whether each upcoming buyer really received their ticket.
    ("verify-with-brevo", 6 * 3600, _verify_with_brevo),
    ("host-results", 3600, _host_results),
    # Autopilot: the daily check runs once after 8 AM Lagos time (it checks the hour itself).
    ("autopilot-health", 900, _autopilot_health),
    ("autopilot-followups", 3600, _autopilot_followups),
    ("autopilot-payouts", 6 * 3600, _autopilot_payouts),
    # Organiser finder: search for new organisers, email them, notice replies and sign-ups.
    ("scout-find", 3600, _scout_find),
    ("scout-send", 900, _scout_send),
    ("scout-sync", 3600, _scout_sync),
]


class Command(BaseCommand):
    help = "Run Nexivo's scheduled jobs in-process (use when there is no Celery beat)."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run every job once and exit.")
        parser.add_argument("--no-lock", dest="standalone", action="store_false",
                            help="Don't wait for the shared scheduler lock.")

    def handle(self, *args, once=False, **options):
        # Started by itself (Dockerfile): wait for the shared lock so it never
        # runs alongside the copy the web app starts (core/scheduler_boot.py).
        held = None
        if not once and options.get("standalone", True):
            from django.db import connection
            if connection.vendor == "postgresql" and not options.get("_boot"):
                from core.scheduler_boot import try_become_scheduler
                while held is None:
                    held = try_become_scheduler()
                    if held is None:
                        time.sleep(60)
        last_run = {}
        first = {name: True for name, _, _ in JOBS}
        logger.info("Scheduler started: %s", ", ".join(n for n, _, _ in JOBS))

        while True:
            now = time.monotonic()
            for name, every, job in JOBS:
                if not once and now - last_run.get(name, -every) < every:
                    continue
                close_old_connections()
                try:
                    result = job(first[name])
                    logger.info("Scheduler %s: %s", name, result)
                except Exception as exc:  # one failing job must not stop the rest
                    logger.error("Scheduler %s failed: %s", name, exc)
                finally:
                    close_old_connections()
                last_run[name] = time.monotonic()
                first[name] = False
            if once:
                return
            time.sleep(20)
