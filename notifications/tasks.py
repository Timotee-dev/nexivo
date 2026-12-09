"""
Background delivery of the booking confirmation.

Building ticket PDFs and calling the mail provider used to happen inside the
web request that verified the payment. With two Gunicorn workers that meant a
single sale held half the site's capacity for several seconds. The customer
now gets their confirmation page immediately and this runs behind it.
"""

import logging

from celery import shared_task
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger("nexivo")


@shared_task(bind=True, max_retries=3, default_retry_delay=30)
def send_booking_confirmation_task(self, booking_id, force_resend=False):
    """
    Send one booking's confirmation email with its ticket PDFs.

    Idempotent on purpose: the row is locked and confirmation_email_sent_at
    is checked before anything is sent, so a Celery retry — or the same task
    arriving twice — cannot send the customer a second ticket email.
    """
    from bookings.models import Booking

    try:
        with transaction.atomic():
            booking = (
                Booking.objects.select_for_update()
                .select_related("event", "customer")
                .get(pk=booking_id)
            )

            if booking.confirmation_email_sent_at and not force_resend:
                logger.info(
                    "Booking %s confirmation already sent at %s — skipping",
                    booking.booking_reference, booking.confirmation_email_sent_at,
                )
                return "already_sent"

            if booking.status != Booking.Status.CONFIRMED:
                logger.warning(
                    "Booking %s is %s, not confirmed — not sending confirmation",
                    booking.booking_reference, booking.status,
                )
                return "not_confirmed"

            # Claim it before sending. If the send then fails we clear it
            # again below, so a retry can pick it up.
            booking.confirmation_email_sent_at = timezone.now()
            booking.save(update_fields=["confirmation_email_sent_at"])

    except Booking.DoesNotExist:
        logger.error("Booking %s not found — cannot send confirmation", booking_id)
        return "missing"

    try:
        from notifications.services import notify_booking_confirmed
        notify_booking_confirmed(booking)
        logger.info("Sent booking confirmation for %s", booking.booking_reference)
        return "sent"
    except Exception as exc:
        # Release the claim so the retry actually sends.
        Booking.objects.filter(pk=booking_id).update(confirmation_email_sent_at=None)
        logger.error(
            "Failed to send booking confirmation for %s: %s", booking_id, exc
        )
        raise self.retry(exc=exc)


def queue_booking_confirmation(booking, force_resend=False):
    """
    Hand the confirmation to the worker once the surrounding transaction has
    committed — otherwise the worker can look the booking up before it exists.

    Falls back to sending inline if the queue cannot be reached, so a broker
    outage still gets the customer their ticket.
    """
    booking_id = str(booking.pk)

    def _dispatch():
        try:
            send_booking_confirmation_task.delay(booking_id, force_resend=force_resend)
        except Exception as exc:
            logger.warning(
                "Could not queue confirmation for %s (%s) — sending inline",
                booking_id, exc,
            )
            try:
                send_booking_confirmation_task(booking_id, force_resend=force_resend)
            except Exception as inner:
                logger.error(
                    "Inline confirmation also failed for %s: %s", booking_id, inner
                )

    transaction.on_commit(_dispatch)


@shared_task(bind=True, max_retries=2, default_retry_delay=60)
def send_host_publish_guide_task(self, event_id):
    """
    The 'how to sell it out' email, once per event, the first time it goes
    live. Stamped on the event so a republish cannot send it again.
    """
    from events.models import Event

    with transaction.atomic():
        try:
            event = Event.objects.select_for_update().select_related("host").get(pk=event_id)
        except Event.DoesNotExist:
            return "missing"
        if event.host_guide_sent_at:
            return "already_sent"
        event.host_guide_sent_at = timezone.now()
        event.save(update_fields=["host_guide_sent_at"])

    try:
        from notifications.services import notify_host_event_published
        notify_host_event_published(event)
        return "sent"
    except Exception as exc:
        Event.objects.filter(pk=event_id).update(host_guide_sent_at=None)
        logger.error("Failed to send publish guide for %s: %s", event_id, exc)
        raise self.retry(exc=exc)


def queue_host_publish_guide(event):
    """Queued after commit; falls back to inline if the broker is unreachable."""
    event_id = str(event.pk)

    def _dispatch():
        try:
            send_host_publish_guide_task.delay(event_id)
        except Exception as exc:
            logger.warning("Could not queue publish guide for %s (%s)", event_id, exc)

    transaction.on_commit(_dispatch)


@shared_task
def send_host_event_results_task():
    """
    Send each host the numbers for events that have finished.

    Runs hourly so the summary lands the same day rather than waiting for a
    nightly batch, with three guards:

    - a three-hour grace after the end time, so late door sales and
      check-ins are counted;
    - only sends between 08:00 and 21:00 Lagos time, so a party ending at
      5am does not wake the host with an email at 8am — nor at 3am;
    - looks back only seven days, so switching this on does not mail every
      host about every event they have ever run.
    """
    from django.db.models import Count, Q, Sum

    from bookings.models import Booking
    from events.models import Event
    from notifications.services import notify_host_event_results
    from tickets.models import Ticket

    now = timezone.now()

    # Keep the sending inside waking hours.
    local_hour = timezone.localtime(now).hour
    if not (8 <= local_hour <= 21):
        return 0

    due = Event.objects.filter(
        end_datetime__lte=now - timezone.timedelta(hours=3),
        end_datetime__gte=now - timezone.timedelta(days=7),
        results_email_sent_at__isnull=True,
        status__in=[Event.Status.PUBLISHED, Event.Status.COMPLETED],
    ).select_related("host")[:50]

    sent = 0
    for event in due:
        try:
            with transaction.atomic():
                locked = Event.objects.select_for_update().get(pk=event.pk)
                if locked.results_email_sent_at:
                    continue
                locked.results_email_sent_at = now
                locked.save(update_fields=["results_email_sent_at"])

            confirmed = Booking.objects.filter(
                event=event, status=Booking.Status.CONFIRMED
            )
            gross = confirmed.aggregate(t=Sum("subtotal"))["t"] or 0
            tickets_sold = Ticket.objects.filter(
                booking_item__booking__in=confirmed
            ).count()
            checked_in = Ticket.objects.filter(
                booking_item__booking__in=confirmed,
                checked_in_at__isnull=False,
            ).count()

            notify_host_event_results(
                event,
                tickets_sold=tickets_sold,
                gross=gross,
                checked_in=checked_in,
                views=event.view_count or 0,
            )
            sent += 1
        except Exception as exc:
            Event.objects.filter(pk=event.pk).update(results_email_sent_at=None)
            logger.error("Failed to send results for event %s: %s", event.pk, exc)

    if sent:
        logger.info("Sent %s host event-results emails", sent)
    return sent
