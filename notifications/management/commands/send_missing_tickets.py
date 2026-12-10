"""
Send the ticket email for every paid booking that never got one.

Runs on every deploy (see Dockerfile), so tickets stuck while the worker was
down go out as soon as the fix is live. Safe to run any time: the send is
idempotent under a row lock, so a booking that already has its email is
skipped, never sent twice.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone


class Command(BaseCommand):
    help = "Send ticket emails for confirmed bookings that never received one."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=30,
                            help="Only bookings confirmed within this many days (default 30).")
        parser.add_argument("--dry-run", action="store_true",
                            help="List what would be sent, send nothing.")

    def handle(self, *args, days, dry_run, **options):
        from bookings.models import Booking
        from notifications.tasks import send_booking_confirmation_task

        since = timezone.now() - timedelta(days=days)
        pending = (Booking.objects
                   .filter(status=Booking.Status.CONFIRMED,
                           confirmation_email_sent_at__isnull=True,
                           confirmed_at__gte=since)
                   .order_by("confirmed_at")
                   .values_list("pk", "booking_reference")[:200])

        sent = failed = 0
        for pk, ref in pending:
            if dry_run:
                self.stdout.write(f"would send {ref}")
                continue
            try:
                result = send_booking_confirmation_task(str(pk))
                if result == "sent":
                    sent += 1
                    self.stdout.write(f"sent {ref}")
            except Exception as exc:  # one bad booking must not stop the rest
                failed += 1
                self.stderr.write(f"failed {ref}: {exc}")

        self.stdout.write(f"send_missing_tickets: {sent} sent, {failed} failed")
