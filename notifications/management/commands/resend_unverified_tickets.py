"""
Make sure every buyer of an upcoming event really got their ticket email,
by asking Brevo rather than trusting our own "sent" mark.

Before the fix to send_booking_confirmation_task, a booking was marked sent
*before* the email went out, and a rejected email was ignored. So some
bookings say "sent" though Brevo never received anything. This finds them
and sends again. A buyer who already has their email is left alone.
"""

import logging
from collections import Counter
from datetime import timedelta

import requests
from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

logger = logging.getLogger("nexivo")
BREVO_EVENTS_URL = "https://api.brevo.com/v3/smtp/statistics/events"


def brevo_ticket_subjects(email, days=30):
    """
    Subjects of ticket emails Brevo accepted for this address, plus any
    bounce/block/invalid events. Returns None if Brevo can't be asked.
    """
    key = getattr(settings, "BREVO_API_KEY", "")
    if not key:
        return None
    resp = requests.get(
        BREVO_EVENTS_URL,
        params={"email": email, "days": days, "limit": 100},
        headers={"api-key": key, "accept": "application/json"},
        timeout=15,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Brevo {resp.status_code}: {resp.text[:200]}")
    events = resp.json().get("events") or []
    accepted = Counter(
        e.get("subject", "") for e in events if e.get("event") == "requests"
    )
    problems = {e.get("event") for e in events
                if e.get("event") in ("hardBounces", "blocked", "invalid", "error")}
    return accepted, problems


class Command(BaseCommand):
    help = "Resend ticket emails that Brevo never received, for upcoming events."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, dry_run=False, **options):
        from bookings.models import Booking
        from notifications.tasks import send_booking_confirmation_task

        now = timezone.now()
        bookings = list(
            Booking.objects.filter(
                status=Booking.Status.CONFIRMED,
                confirmation_email_sent_at__isnull=False,
                event__end_datetime__gte=now,
                confirmed_at__gte=now - timedelta(days=25),  # inside Brevo's log window
            ).select_related("customer", "event").order_by("confirmed_at")
        )

        # Group by buyer so Brevo is asked once per email address.
        by_email = {}
        for b in bookings:
            by_email.setdefault(b.customer.email.lower(), []).append(b)

        resent = ok = failed = 0
        for email, theirs in by_email.items():
            try:
                found = brevo_ticket_subjects(email)
            except Exception as exc:
                failed += 1
                self.stderr.write(f"could not check {email}: {exc}")
                continue
            if found is None:
                self.stderr.write("BREVO_API_KEY not set — cannot verify")
                return
            accepted, problems = found

            # A buyer with two bookings for one event needs two emails.
            need = Counter(f"Booking confirmed — {b.event.title}" for b in theirs)
            for b in theirs:
                subject = f"Booking confirmed — {b.event.title}"
                if accepted[subject] >= need[subject]:
                    ok += 1
                    continue
                need[subject] -= 1  # this one is short; send it
                note = f" (Brevo reports: {', '.join(sorted(problems))})" if problems else ""
                if dry_run:
                    self.stdout.write(f"would resend {b.booking_reference} to {email}{note}")
                    continue
                try:
                    send_booking_confirmation_task(str(b.pk), force_resend=True)
                    resent += 1
                    self.stdout.write(f"resent {b.booking_reference} to {email}{note}")
                except Exception as exc:
                    failed += 1
                    self.stderr.write(f"failed {b.booking_reference}: {exc}")

        self.stdout.write(
            f"resend_unverified_tickets: {resent} resent, {ok} confirmed delivered, {failed} failed"
        )
