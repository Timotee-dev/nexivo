"""
Celery application instance for Nexivo.
Workers are started with: celery -A config worker -l info
Beat scheduler: celery -A config beat -l info --scheduler django_celery_beat.schedulers:DatabaseScheduler
"""

import os

from celery import Celery
from django.conf import settings

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("nexivo")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


# ── Scheduled tasks ────────────────────────────────────────────────────
@app.on_after_finalize.connect
def setup_periodic_tasks(sender, **kwargs):
    from celery.schedules import crontab

    # Expire stale pending bookings every 2 minutes
    sender.add_periodic_task(120.0, expire_stale_bookings_task.s(), name="expire-stale-bookings")

    # Run automatic payout scheduling every hour
    sender.add_periodic_task(3600.0, schedule_payouts_task.s(), name="schedule-host-payouts")

    # Daily reconciliation at 02:00 Africa/Lagos
    sender.add_periodic_task(
        crontab(hour=2, minute=0),
        run_reconciliation_task.s(),
        name="daily-reconciliation",
    )

    # 24h event reminders: check every 15 minutes
    sender.add_periodic_task(900.0, send_event_reminders_task.s(), name="event-reminders")

    # Safety net for paid-but-unconfirmed bookings, every 2 minutes
    sender.add_periodic_task(
        120.0, sweep_unconfirmed_payments_task.s(), name="sweep-unconfirmed-payments"
    )

    # Host results summary, hourly. The task itself only sends between
    # 08:00 and 21:00 Lagos and waits 3 hours after an event ends, so the
    # host gets their numbers the same day without a 3am email.
    from notifications.tasks import send_host_event_results_task
    sender.add_periodic_task(
        3600.0,
        send_host_event_results_task.s(),
        name="host-event-results",
    )


@app.task(bind=True, max_retries=3, default_retry_delay=60)
def expire_stale_bookings_task(self):
    try:
        from bookings.services import expire_stale_bookings
        count = expire_stale_bookings()
        return {"expired": count}
    except Exception as exc:
        raise self.retry(exc=exc)


@app.task(bind=True, max_retries=2)
def sweep_unconfirmed_payments_task(self, hours=24):
    """
    Safety net for the worst failure this platform has: the customer's money
    leaves their account and no ticket is ever issued.

    Confirmation normally happens twice over — the browser coming back from
    the gateway, and the gateway's webhook. Both can fail: the buyer closes
    the tab, the webhook never arrives or arrives while the service is
    asleep. When both miss, the booking sits on Pending Payment forever and
    nobody finds out until the buyer complains.

    So every two minutes we ask the gateway directly about every payment
    still pending, and finalise the ones it reports as paid. The gateway is
    the source of truth for money; this just stops us from taking its word
    for it only when we happen to be listening.

    verify_and_finalize_payment() locks the row and is idempotent, so this
    cannot double-confirm a booking or re-send a ticket that already went.
    """
    import logging
    from datetime import timedelta

    from django.utils import timezone

    logger = logging.getLogger(__name__)

    try:
        from payments.models import Payment
        from payments.services import verify_and_finalize_payment

        now = timezone.now()
        stale = list(
            Payment.objects.filter(
                status__in=[Payment.Status.PENDING, Payment.Status.INITIALIZED],
                # Old enough that the normal paths have had their chance,
                # recent enough that we are not re-checking ancient attempts.
                created_at__lte=now - timedelta(minutes=2),
                created_at__gte=now - timedelta(hours=hours),
            )
            .select_related("booking")
            .order_by("created_at")[:200]
        )

        rescued = 0
        for payment in stale:
            try:
                result = verify_and_finalize_payment(payment)
                if result.status == Payment.Status.SUCCESSFUL:
                    rescued += 1
                    logger.warning(
                        "Sweeper rescued payment %s (%s): gateway said paid but the "
                        "booking was still unconfirmed.",
                        payment.gateway_reference,
                        payment.id,
                    )
            except Exception as e:
                # One bad payment must not stop the rest of the sweep.
                logger.error("Sweeper failed on payment %s: %s", payment.gateway_reference, e)

        return f"checked {len(stale)} pending payment(s), rescued {rescued}"
    except Exception as exc:
        raise self.retry(exc=exc)


@app.task(bind=True, max_retries=3, default_retry_delay=300)
def schedule_payouts_task(self):
    try:
        from payouts.services import schedule_due_payouts
        payouts = schedule_due_payouts()
        return {"scheduled": len(payouts)}
    except Exception as exc:
        raise self.retry(exc=exc)


@app.task(bind=True, max_retries=2)
def run_reconciliation_task(self):
    try:
        from payments.reconciliation import reconcile_all_gateways
        return reconcile_all_gateways()
    except Exception as exc:
        raise self.retry(exc=exc)


@app.task(bind=True, max_retries=3, default_retry_delay=120)
def send_event_reminders_task(self):
    """Send 24h-before reminders for events starting in the next 25 hours."""
    try:
        from django.utils import timezone
        from bookings.models import Booking
        from notifications.services import notify_event_reminder

        window_start = timezone.now() + timezone.timedelta(hours=23)
        window_end   = timezone.now() + timezone.timedelta(hours=25)

        upcoming = Booking.objects.filter(
            status=Booking.Status.CONFIRMED,
            event__start_datetime__gte=window_start,
            event__start_datetime__lte=window_end,
        ).select_related("event", "customer")

        count = 0
        for booking in upcoming:
            notify_event_reminder(booking)
            count += 1
        return {"reminders_sent": count}
    except Exception as exc:
        raise self.retry(exc=exc)


# ── Async notification tasks (replace synchronous calls) ────────────────

@app.task(bind=True, max_retries=5, default_retry_delay=30)
def notify_async(self, trigger_name: str, **kwargs):
    """
    Generic async notification dispatcher. trigger_name maps to a function
    in notifications.services. Object IDs are passed as kwargs and
    re-fetched inside the task to avoid serialising full model instances.
    """
    try:
        from notifications import services
        trigger = getattr(services, trigger_name, None)
        if not trigger:
            return {"error": f"Unknown trigger: {trigger_name}"}

        # Resolve model instances from IDs
        resolved = _resolve_objects(kwargs)
        trigger(**resolved)
        return {"triggered": trigger_name}
    except Exception as exc:
        raise self.retry(exc=exc)


def _resolve_objects(kwargs: dict) -> dict:
    from bookings.models import Booking
    from payments.models import Payment, Refund
    from payouts.models import Payout
    from tickets.models import TicketTransfer
    from accounts.models import HostProfile

    resolved = {}
    if "booking_id" in kwargs:
        resolved["booking"] = Booking.objects.get(pk=kwargs["booking_id"])
    if "payment_id" in kwargs:
        resolved["payment"] = Payment.objects.get(pk=kwargs["payment_id"])
    if "refund_id" in kwargs:
        resolved["refund"] = Refund.objects.get(pk=kwargs["refund_id"])
    if "payout_id" in kwargs:
        resolved["payout"] = Payout.objects.get(pk=kwargs["payout_id"])
    if "transfer_id" in kwargs:
        resolved["transfer"] = TicketTransfer.objects.get(pk=kwargs["transfer_id"])
    if "host_profile_id" in kwargs:
        resolved["host_profile"] = HostProfile.objects.get(pk=kwargs["host_profile_id"])
    return resolved


@app.task(bind=True, max_retries=5, default_retry_delay=60)
def create_host_subaccounts_task(self, host_profile_id: str):
    try:
        from payments.tasks import create_host_subaccounts
        create_host_subaccounts(host_profile_id)
    except Exception as exc:
        raise self.retry(exc=exc)
