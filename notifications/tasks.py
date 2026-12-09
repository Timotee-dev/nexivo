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
