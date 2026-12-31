"""
What the assistant can actually do, not just say.

Privacy rules, kept on purpose:
  * Tickets are only ever resent to the email they were bought with, never
    to an address typed in the chat that differs from it.
  * Someone who isn't signed in as that email gets the same reply whether
    or not the email has bookings, so the chat can't be used to find out
    who bought tickets to what.
  * Host money details are shown only to the signed-in host they belong to.
"""
import logging
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError
from django.utils import timezone

from autopilot.knowledge import SITE

logger = logging.getLogger("nexivo.autopilot")

RESENDS_PER_EMAIL_PER_DAY = 3


def once(kind, key, detail=""):
    """Record (kind, key). True the first time, False if it was already done."""
    from django.db import transaction
    from autopilot.models import AutopilotLog
    try:
        with transaction.atomic():      # a savepoint, so a duplicate doesn't break the caller's transaction
            AutopilotLog.objects.create(kind=kind, key=key[:200], detail=detail[:2000])
        return True
    except IntegrityError:
        return False


def _owns(user, email):
    return bool(user and user.is_authenticated and user.email.lower() == email.lower())


def _confirmed_bookings(email):
    from bookings.models import Booking
    return (Booking.objects.filter(customer_email__iexact=email, status=Booking.Status.CONFIRMED,
                                   event__end_datetime__gte=timezone.now() - timedelta(days=2))
            .select_related("event"))


def _resend_allowed(email):
    day = timezone.localdate().isoformat()
    for n in range(RESENDS_PER_EMAIL_PER_DAY):
        if once("resend", f"{email.lower()}:{day}:{n}"):
            return True
    return False


def resend_tickets(*, email, user=None):
    from notifications.tasks import queue_booking_confirmation

    if not _resend_allowed(email):
        return {"text": "I've already resent tickets to that email a few times today. Please check your spam "
                        "and Promotions folders. If they're still not there, I've passed it to the team.",
                "action": "resend: daily limit reached", "escalate": True}
    bookings = list(_confirmed_bookings(email))
    for b in bookings:
        queue_booking_confirmation(b, force_resend=True)
    action = f"resent {len(bookings)} booking(s)"
    if _owns(user, email):
        if not bookings:
            return {"text": "I couldn't find tickets for upcoming events on your account. If you paid with a "
                            "different email, tell me that one. If money left your account, say \"I paid but "
                            "got no ticket\" and I'll check with Paystack.", "action": action}
        names = ", ".join(sorted({b.event.title for b in bookings}))
        return {"text": f"Done. I've resent your tickets for {names} to {email}. They usually arrive within "
                        "a minute; check spam or Promotions if you don't see them.", "action": action}
    return {"text": f"Done. If {email} has tickets for an upcoming event, I've just resent them to that inbox. "
                    "They usually arrive within a minute; check spam or Promotions too. Nothing arrived? Say "
                    "\"I paid but got no ticket\" and I'll check the payment with Paystack.",
            "action": action}


def recheck_payment(*, email, user=None):
    from payments.models import Payment
    from payments.services import verify_and_finalize_payment

    since = timezone.now() - timedelta(days=3)
    pending = list(Payment.objects.filter(
        booking__customer_email__iexact=email, created_at__gte=since,
        status__in=[Payment.Status.PENDING, Payment.Status.INITIALIZED, Payment.Status.FAILED],
    ).order_by("-created_at")[:5])
    fixed = 0
    for p in pending:
        try:
            if verify_and_finalize_payment(p).status == Payment.Status.SUCCESSFUL:
                fixed += 1
        except Exception as exc:  # gateway down: the team still gets the case
            logger.warning("Assistant re-check of %s failed: %s", p.gateway_reference, exc)
    resent = resend_tickets(email=email, user=user) if not fixed else None
    action = f"rechecked {len(pending)} payment(s), {fixed} confirmed"

    if fixed:
        return {"text": "Found it. Paystack confirms your payment went through, so your booking is now confirmed "
                        f"and the tickets are on their way to {email}.", "action": action}
    if _owns(user, email) and resent and "resent 0" not in resent["action"]:
        return {"text": "Your payment is confirmed and I've resent your tickets to your email.", "action": action}
    return {"text": "I checked with Paystack and couldn't match a completed payment to that email yet. "
                    "Bank transfers can take up to 30 minutes to show. If money left your account and no ticket "
                    "arrives, your bank normally reverses it within 24 hours, and I've passed your case to the "
                    "team to trace it for you.", "action": action, "escalate": True}


def host_drafts(*, user=None, **_):
    from events.models import Event
    if not (user and user.is_authenticated and user.is_host):
        return None
    drafts = list(Event.objects.filter(host=user, status=Event.Status.DRAFT).order_by("-created_at")[:5])
    if not drafts:
        live = Event.objects.filter(host=user, status=Event.Status.PUBLISHED,
                                    end_datetime__gte=timezone.now()).count()
        if live:
            return {"text": f"Your {live} upcoming event(s) are published and visible. If one isn't showing in "
                            "search, open its link from your dashboard and share that directly, since search can "
                            "take a minute to update.", "action": "checked host events"}
        return None
    lines = "\n".join(f"• {e.title}: {SITE}/dashboard/events/{e.slug}/manage/" for e in drafts)
    profile = getattr(user, "host_profile", None)
    bank = "" if (profile and profile.can_sell_paid_tickets) else (
        f"\n\nFor paid tickets, add your bank account first: {SITE}/auth/setup-bank/")
    return {"text": f"These are still drafts, which only you can see. Open each one and click Publish:\n{lines}"
                    f"{bank}", "action": f"listed {len(drafts)} draft(s)"}


def host_payouts(*, user=None, **_):
    """A signed-in host's recent sales and what Paystack has paid out for them."""
    from payments.models import Payment
    if not (user and user.is_authenticated and user.is_host):
        return None
    profile = getattr(user, "host_profile", None)
    since = timezone.now() - timedelta(days=14)
    paid = Payment.objects.filter(booking__event__host=user, status=Payment.Status.SUCCESSFUL,
                                  paid_at__gte=since)
    total = sum((p.host_payout_amount for p in paid), 0)
    if not profile or not profile.paystack_subaccount_code:
        return {"text": f"You don't have a payout account set up yet, so I can't trace payouts. Add your bank at "
                        f"{SITE}/auth/setup-bank/. I've told the team too.",
                "action": "no subaccount", "escalate": True}
    lines, worry = [f"Your share of sales in the last 14 days: ₦{total:,.2f}."], False
    try:
        from payments.gateways.paystack import PaystackClient
        client = PaystackClient()
        sub = client.get_subaccount(subaccount_code=profile.paystack_subaccount_code)
        if sub and (sub.get("active") is False or sub.get("is_verified") is False):
            worry = True
            lines.append("Your payout account is waiting for verification at Paystack, which can hold payouts. "
                         "The team has been told to sort it out.")
        settlements = client.list_settlements(subaccount_code=profile.paystack_subaccount_code,
                                              from_date=since.date())
        for s in settlements[:3]:
            amount = (s.get("total_amount") or s.get("effective_amount") or 0) / 100
            when = (s.get("settlement_date") or s.get("createdAt") or "")[:10]
            status = s.get("status", "")
            if status == "failed":
                worry = True
            lines.append(f"• {when}: ₦{amount:,.2f} — {status}")
        if not settlements:
            lines.append("Paystack hasn't made a payout for these sales yet. They normally go out the next "
                         "business day.")
    except Exception as exc:
        logger.warning("Assistant payout lookup failed for %s: %s", user.email, exc)
        worry = True
        lines.append("I couldn't reach Paystack just now, so I've passed this to the team to check.")
    if worry:
        lines.append("I've flagged this for the team.")
    else:
        lines.append("\"success\" means Paystack sent it to your bank. If a successful payout isn't in your "
                     "account after a day, ask your bank to trace a Paystack transfer on that date, or tell me "
                     "and I'll pass it on.")
    return {"text": "\n".join(lines), "action": "payout lookup", "escalate": worry}


ACTIONS = {
    "resend_tickets": resend_tickets,
    "recheck_payment": recheck_payment,
    "host_drafts": host_drafts,
    "host_payouts": host_payouts,
}


def alert_recipients():
    return sorted({e.strip() for e in getattr(settings, "NEXORA_ALERT_EMAILS", "").split(",") if e.strip()})
