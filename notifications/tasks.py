"""
Background delivery of the booking confirmation.

Building ticket PDFs and calling the mail provider used to happen inside the
web request that verified the payment. With two Gunicorn workers that meant a
single sale held half the site's capacity for several seconds. The customer
now gets their confirmation page immediately and this runs behind it.
"""

import logging
import threading
import time

from celery import shared_task
from django.conf import settings
from django.db import close_old_connections, transaction
from django.utils import timezone

logger = logging.getLogger("nexivo")

# Sentinel for send_booking_confirmation_task's only_if_sent_at: "no condition".
_ANY = "__any__"


@shared_task(bind=True, max_retries=3, default_retry_delay=30)
def send_booking_confirmation_task(self, booking_id, force_resend=False, only_if_sent_at=_ANY):
    """
    Send one booking's confirmation email with its ticket PDFs.

    Idempotent on purpose: the row is locked and confirmation_email_sent_at
    is checked before anything is sent, so a Celery retry — or the same task
    arriving twice — cannot send the customer a second ticket email.
    """
    from bookings.models import Booking

    # The row stays locked for the whole send and is only marked sent once
    # the mail provider has accepted the email. Marking it first (as before)
    # meant a send that died half-way — a killed request, a rejected email —
    # was recorded as sent, and no sweep would ever retry it. Now a failure
    # rolls the transaction back, the booking stays unsent, and the
    # scheduler's missing-ticket sweep picks it up. The lock still stops two
    # senders running at once: the second waits, then sees it was sent.
    try:
        with transaction.atomic():
            booking = (
                Booking.objects.select_for_update()
                .select_related("event", "customer")
                .get(pk=booking_id)
            )

            # Used by the watchdog on a deliberate resend: send only if nobody
            # has sent since the resend was asked for.
            if only_if_sent_at != _ANY:
                current = booking.confirmation_email_sent_at
                current = current.isoformat() if current else ""
                if current != only_if_sent_at:
                    return "already_sent"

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

            from notifications.services import notify_booking_confirmed
            notify_booking_confirmed(booking)

            booking.confirmation_email_sent_at = timezone.now()
            booking.save(update_fields=["confirmation_email_sent_at"])

    except Booking.DoesNotExist:
        logger.error("Booking %s not found — cannot send confirmation", booking_id)
        return "missing"
    except Exception as exc:
        logger.error("Failed to send booking confirmation for %s: %s", booking_id, exc)
        raise self.retry(exc=exc)

    logger.info("Sent booking confirmation for %s", booking.booking_reference)
    return "sent"


def _send_inline(booking_id, **kwargs):
    try:
        return send_booking_confirmation_task(booking_id, **kwargs)
    except Exception as exc:
        logger.error("Inline confirmation failed for %s: %s", booking_id, exc)


def _watchdog(booking_id, force_resend, sent_at_before, delay):
    """
    The queue only proves Redis took the job, not that a worker will run it.
    If the worker is stopped or crashed the job waits forever and the buyer,
    who has paid, never gets a ticket. So the web process checks back and
    sends it itself if nothing has gone out by then. The task is idempotent
    under a row lock, so this cannot produce a second email.
    """
    from bookings.models import Booking

    time.sleep(delay)
    close_old_connections()
    try:
        sent_at = (
            Booking.objects.filter(pk=booking_id)
            .values_list("confirmation_email_sent_at", flat=True)
            .first()
        )
        sent_iso = sent_at.isoformat() if sent_at else ""
        if force_resend:
            if sent_iso != sent_at_before:
                return
            logger.warning("Resend for %s not picked up by the worker — sending inline", booking_id)
            _send_inline(booking_id, force_resend=True, only_if_sent_at=sent_at_before)
        else:
            if sent_at:
                return
            logger.warning("Ticket email for %s not picked up by the worker — sending inline", booking_id)
            _send_inline(booking_id)
    except Exception as exc:
        logger.error("Ticket watchdog failed for %s: %s", booking_id, exc)
    finally:
        close_old_connections()


def queue_booking_confirmation(booking, force_resend=False):
    """
    Hand the confirmation to the worker once the surrounding transaction has
    committed — otherwise the worker can look the booking up before it exists.

    Two safety nets, because a paid customer without a ticket is the worst
    failure this site has:
      * the queue can't be reached  -> send inline right away
      * the queue took it but no worker ran it in time -> the watchdog sends it
    """
    booking_id = str(booking.pk)
    sent = booking.confirmation_email_sent_at
    sent_at_before = sent.isoformat() if sent else ""
    delay = getattr(settings, "TICKET_EMAIL_WATCHDOG_SECONDS", 90)

    def _dispatch():
        from notifications.background import run_in_background
        how = run_in_background(send_booking_confirmation_task, booking_id,
                                force_resend=force_resend)

        # Only a queued job can sit unrun; a thread or inline send is already
        # under way. The scheduler's missing-ticket sweep backs up both.
        if how == "queued" and delay and delay > 0:
            threading.Thread(
                target=_watchdog,
                args=(booking_id, force_resend, sent_at_before, delay),
                daemon=True,
                name=f"ticket-watchdog-{booking_id}",
            ).start()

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
    """Runs after commit, in the background (see notifications.background)."""
    event_id = str(event.pk)

    def _dispatch():
        from notifications.background import run_in_background
        run_in_background(send_host_publish_guide_task, event_id)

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
                event=event, status=Booking.Status.CONFIRMED, is_complimentary=False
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


# ── Host sale alert ──────────────────────────────────────────────────────

@shared_task(bind=True, max_retries=2, default_retry_delay=60)
def notify_host_of_sale_task(self, booking_id):
    """
    Email the host each time someone buys a ticket to their event.
    Sent once per booking (host_notified_at); complimentary tickets don't count.
    """
    from bookings.models import Booking
    from notifications.channels.email_channel import send_email
    from notifications.services import _sym
    from tickets.models import Ticket

    with transaction.atomic():
        booking = (Booking.objects.select_for_update()
                   .select_related("event", "event__host", "customer").filter(pk=booking_id).first())
        if (not booking or booking.is_complimentary or booking.host_notified_at
                or booking.status != Booking.Status.CONFIRMED):
            return "skipped"
        booking.host_notified_at = timezone.now()
        booking.save(update_fields=["host_notified_at"])

    event = booking.event
    host = event.host
    items = [f"{i.quantity} × {i.ticket_type.name}" for i in booking.items.select_related("ticket_type")]
    sold = Ticket.objects.filter(event=event, booking_item__booking__is_complimentary=False) \
        .exclude(status__in=[Ticket.Status.CANCELLED, Ticket.Status.REFUNDED]).count()
    sym = _sym(booking.currency)
    buyer = booking.customer_name or "Someone"
    ctx = {
        "host_name": host.first_name or "there",
        "buyer_name": buyer,
        "items": items,
        "amount": f"{sym}{booking.subtotal:,.2f}",
        "event_title": event.title,
        "total_sold": sold,
        "booking_reference": booking.booking_reference,
        "dashboard_url": f"{settings.FRONTEND_URL.rstrip('/')}/dashboard/events/{event.slug}/manage/",
    }
    ok, err = send_email(
        to_email=host.email,
        subject=f"🎟️ New ticket sale — {event.title}",
        body="", template="emails/host_new_sale.html", context=ctx,
    )
    if not ok:
        # Let a retry try again rather than marking it done.
        Booking.objects.filter(pk=booking_id).update(host_notified_at=None)
        logger.warning("Host sale email failed for %s: %s", booking_id, err)
    return "sent" if ok else "failed"


def queue_host_sale_alert(booking):
    booking_id = str(booking.pk)

    def _dispatch():
        from notifications.background import run_in_background
        run_in_background(notify_host_of_sale_task, booking_id)

    transaction.on_commit(_dispatch)


# ── Nexora alert: a host created an event ────────────────────────────────

@shared_task(bind=True, max_retries=2, default_retry_delay=60)
def notify_admin_new_event_task(self, event_id):
    """Email Nexivo's super-admins (plus NEXORA_ALERT_EMAILS) when a host creates an event."""
    from accounts.models import User
    from events.models import Event
    from notifications.channels.email_channel import send_email
    from notifications.services import _sym

    event = Event.objects.select_related("host").filter(pk=event_id).first()
    if not event:
        return "missing"
    from django.db.models import Q
    to = set(User.objects.filter(Q(role=User.Role.SUPER_ADMIN) | Q(is_superuser=True), is_active=True)
             .values_list("email", flat=True))
    to |= {e.strip() for e in getattr(settings, "NEXORA_ALERT_EMAILS", "").split(",") if e.strip()}
    to.discard(event.host.email)       # don't alert yourself about your own event
    if not to:
        return "no recipients"

    tiers = [f"{t.name} — {'Free' if t.is_free else _sym(t.currency) + f'{t.price:,.0f}'} ({t.quantity_total})"
             for t in event.ticket_types.all()]
    base = settings.FRONTEND_URL.rstrip("/")
    host = event.host
    profile = getattr(host, "host_profile", None)
    ctx = {
        "event_title": event.title,
        "host_name": host.get_full_name() or host.email,
        "host_email": host.email,
        "host_phone": getattr(host, "phone_number", "") or "—",
        "has_payout": bool(profile and profile.can_sell_paid_tickets),
        "country": getattr(profile, "country_code", "NG"),
        "status": event.get_status_display(),
        "when": timezone.localtime(event.start_datetime).strftime("%a %d %b %Y, %I:%M %p") if event.start_datetime else "—",
        "where": ", ".join(x for x in [event.venue_name, event.city] if x) or "—",
        "tiers": tiers,
        "event_url": f"{base}/events/{event.slug}/",
        "admin_url": f"{base}/admin/events/event/{event.id}/change/",
    }
    sent = 0
    for email in sorted(to):
        ok, err = send_email(to_email=email, subject=f"🆕 New event on Nexivo — {event.title}",
                             body="", template="emails/admin_new_event.html", context=ctx)
        sent += bool(ok)
        if not ok:
            logger.warning("New-event alert to %s failed: %s", email, err)
    return f"sent {sent}"


def queue_admin_new_event_alert(event):
    event_id = str(event.pk)

    def _dispatch():
        from notifications.background import run_in_background
        run_in_background(notify_admin_new_event_task, event_id)

    transaction.on_commit(_dispatch)
