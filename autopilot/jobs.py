"""
Autopilot jobs, run by the site's scheduler (core/scheduler_boot.py).

  daily_health     every morning: fixes what it can, emails Nexora only if
                   something still needs a person
  host_followups   hourly: welcome hosts who haven't created an event, nudge
                   drafts that were never published (day 1 and day 3)
  payout_watchdog  every 6 hours: checks each selling host's Paystack payout
                   account and payouts; flags unverified accounts, failed
                   payouts and payouts that look missing

Every email goes out at most once (AutopilotLog), so restarts and two
processes running at the same time can't double-send.
"""
import logging
from datetime import timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.utils import timezone

from autopilot.actions import alert_recipients, once
from autopilot.knowledge import SITE

logger = logging.getLogger("nexivo.autopilot")
LAGOS = ZoneInfo("Africa/Lagos")
HEALTH_HOUR = 8          # 8 AM Lagos time


def _send(to, subject, template, ctx):
    from notifications.channels.email_channel import send_email
    ok, err = send_email(to_email=to, subject=subject, body="", template=template, context=ctx)
    if not ok:
        logger.warning("Autopilot email to %s failed: %s", to, err)
    return ok


def _hosts():
    from accounts.models import User
    return User.objects.filter(role=User.Role.HOST, is_active=True, is_superuser=False)


# ── 1. Daily health check ────────────────────────────────────────────────

def daily_health(force=False):
    now_lagos = timezone.now().astimezone(LAGOS)
    if not force:
        if now_lagos.hour < HEALTH_HOUR:
            return "not yet 8am"
        if not once("health", now_lagos.date().isoformat()):
            return "already ran today"
    issues, fixed = [], []

    # a) Paystack says paid, Nexivo doesn't: confirm it now.
    try:
        _reconcile_with_paystack(issues, fixed)
    except Exception as exc:
        issues.append({"title": "Couldn't compare payments with Paystack",
                       "detail": f"Paystack didn't answer the daily check ({str(exc)[:200]}). "
                                 "The 2-minute payment sweep still runs."})

    # b) Paid buyers whose ticket email hasn't gone out.
    from bookings.models import Booking
    stuck = Booking.objects.filter(status=Booking.Status.CONFIRMED, confirmation_email_sent_at__isnull=True,
                                   confirmed_at__lte=timezone.now() - timedelta(minutes=15))
    if stuck.exists():
        from django.core.management import call_command
        from io import StringIO
        call_command("send_missing_tickets", stdout=StringIO())
        still = list(stuck.values_list("booking_reference", "customer_email")[:10])
        if still:
            issues.append({"title": f"{len(still)} paid booking(s) without a ticket email",
                           "detail": "Resend was tried and didn't go through:\n" +
                                     "\n".join(f"{r} — {e}" for r, e in still),
                           "url": f"{SITE}/admin/bookings/booking/?confirmation_email_sent_at__isnull=True"})
        else:
            fixed.append("resent missing tickets")

    # c) Things only a person can decide.
    from payments.models import Payment
    from disputes.models import Dispute
    flagged = Payment.objects.filter(flagged_for_review=True).count()
    if flagged:
        issues.append({"title": f"{flagged} payment(s) flagged as risky",
                       "detail": "Review them and clear or refund.",
                       "url": f"{SITE}/admin/payments/payment/?flagged_for_review__exact=1"})
    disputes = Dispute.objects.filter(status__in=[Dispute.Status.OPEN, Dispute.Status.UNDER_REVIEW]).count()
    if disputes:
        issues.append({"title": f"{disputes} open dispute(s)", "detail": "A buyer is waiting on a decision.",
                       "url": f"{SITE}/admin/disputes/dispute/"})

    # d) Live paid events whose host can't be paid.
    from events.models import Event
    unpaid_hosts = (Event.objects.filter(status=Event.Status.PUBLISHED, end_datetime__gte=timezone.now(),
                                         ticket_types__is_free=False, ticket_types__price__gt=0)
                    .filter(_no_payout("host__host_profile__paystack_subaccount_code"),
                            _no_payout("host__host_profile__flutterwave_subaccount_id"),
                            _no_payout("host__host_profile__stripe_connect_account_id"))
                    .distinct().select_related("host"))
    for e in unpaid_hosts[:10]:
        issues.append({"title": f"{e.title}: host has no payout account",
                       "detail": f"{e.host.get_full_name() or e.host.email} ({e.host.email}) is selling paid "
                                 "tickets but has no payout account, so checkout is blocked.",
                       "url": f"{SITE}/admin/accounts/hostprofile/?q={e.host.email}"})

    # e) Support cases the assistant passed on in the last day.
    from autopilot.models import SupportConversation
    open_cases = SupportConversation.objects.filter(escalated=True,
                                                    created_at__gte=timezone.now() - timedelta(days=1)).count()
    if open_cases:
        issues.append({"title": f"{open_cases} support message(s) passed to you yesterday",
                       "detail": "Each one was emailed to you when it came in. They're all in one place in admin.",
                       "url": f"{SITE}/admin/autopilot/supportconversation/?escalated__exact=1"})

    if issues:
        ctx = {"issues": issues, "fixed": ", ".join(fixed),
               "when": now_lagos.strftime("%a %d %b, %I:%M %p")}
        for to in alert_recipients():
            _send(to, f"⚠️ Nexivo daily check: {len(issues)} to look at", "emails/autopilot_health_alert.html", ctx)
    return f"{len(issues)} issue(s), fixed: {', '.join(fixed) or 'none'}"


def _no_payout(field):
    from django.db.models import Q
    return Q(**{f"{field}__isnull": True}) | Q(**{field: ""})


def _reconcile_with_paystack(issues, fixed):
    from payments.gateways.paystack import PaystackClient
    from payments.models import Payment
    from payments.services import verify_and_finalize_payment

    if not getattr(settings, "PAYSTACK_SECRET_KEY", ""):
        return
    today = timezone.now().date()
    txns = PaystackClient().list_transactions(from_date=today - timedelta(days=2), to_date=today + timedelta(days=1))
    missing = []
    for t in txns:
        ref = t.get("reference") or ""
        if not ref.startswith("NXV-"):
            continue
        p = Payment.objects.filter(gateway_reference=ref).first()
        if p is None:
            missing.append(f"{ref} — not in Nexivo at all")
            continue
        if p.status != Payment.Status.SUCCESSFUL:
            try:
                p = verify_and_finalize_payment(p)
            except Exception as exc:
                logger.warning("Health check couldn't finalise %s: %s", ref, exc)
            if p.status == Payment.Status.SUCCESSFUL:
                fixed.append(f"confirmed {ref}")
            else:
                missing.append(f"{ref} — paid on Paystack, still {p.status} in Nexivo")
    if missing:
        issues.append({"title": f"{len(missing)} Paystack payment(s) not matched",
                       "detail": "\n".join(missing[:10]),
                       "url": f"{SITE}/admin/payments/payment/"})


# ── 2. Host follow-ups ───────────────────────────────────────────────────

def host_followups():
    from events.models import Event
    now = timezone.now()
    base = settings.FRONTEND_URL.rstrip("/")
    sent = 0

    for host in _hosts().filter(date_joined__lte=now - timedelta(hours=24),
                                date_joined__gte=now - timedelta(days=7)):
        if Event.objects.filter(host=host).exists():
            continue
        if not once("host_welcome", str(host.pk)):
            continue
        profile = getattr(host, "host_profile", None)
        sent += _send(host.email, "Ready to put your first event on Nexivo?", "emails/autopilot_host_welcome.html", {
            "host_name": host.first_name or host.get_full_name() or "there",
            "has_bank": bool(profile and profile.can_sell_paid_tickets),
            "bank_url": f"{base}/auth/setup-bank/", "create_url": f"{base}/events/create/",
        })

    drafts = (Event.objects.filter(status=Event.Status.DRAFT, start_datetime__gt=now,
                                   created_at__gte=now - timedelta(days=14), host__is_superuser=False)
              .select_related("host"))
    for e in drafts:
        age = now - e.created_at
        if age >= timedelta(hours=72):
            step, second = "draft_nudge2", True
        elif age >= timedelta(hours=24):
            step, second = "draft_nudge1", False
        else:
            continue
        if not once(step, str(e.pk)):
            continue
        profile = getattr(e.host, "host_profile", None)
        sent += _send(e.host.email,
                      f"{'Still a draft' if second else 'One click from live'}: {e.title}",
                      "emails/autopilot_draft_nudge.html", {
                          "host_name": e.host.first_name or e.host.get_full_name() or "there",
                          "event_title": e.title, "second": second,
                          "has_bank": bool(profile and profile.can_sell_paid_tickets),
                          "is_paid": e.ticket_types.filter(is_free=False, price__gt=0).exists(),
                          "bank_url": f"{base}/auth/setup-bank/",
                          "manage_url": f"{base}/dashboard/events/{e.slug}/manage/",
                      })
    return f"sent {sent}"


# ── 3. Payout watchdog ───────────────────────────────────────────────────

def payout_watchdog():
    from accounts.models import HostProfile
    from payments.gateways.paystack import PaystackClient
    from payments.models import Payment

    if not getattr(settings, "PAYSTACK_SECRET_KEY", ""):
        return "no paystack key"
    now = timezone.now()
    window = now - timedelta(days=10)
    client, findings = PaystackClient(), 0
    profiles = (HostProfile.objects.filter(paystack_subaccount_code__isnull=False)
                .exclude(paystack_subaccount_code="").select_related("user"))
    for prof in profiles:
        paid = Payment.objects.filter(booking__event__host=prof.user, gateway="paystack",
                                      status=Payment.Status.SUCCESSFUL, paid_at__gte=window)
        if not paid.exists():
            continue
        code, host = prof.paystack_subaccount_code, prof.user
        name = host.get_full_name() or host.email
        try:
            sub = client.get_subaccount(subaccount_code=code)
            settlements = client.list_settlements(subaccount_code=code, from_date=window.date())
        except Exception as exc:
            logger.warning("Payout watchdog couldn't reach Paystack for %s: %s", code, exc)
            continue

        if sub and (sub.get("active") is False or sub.get("is_verified") is False):
            if once("sub_unverified", f"{code}:{now:%G-%V}"):
                findings += 1
                _admin_payout(f"Payout account not verified: {name}",
                              f"{name} ({host.email}) has sales but their Paystack subaccount {code} is "
                              f"{'inactive' if sub.get('active') is False else 'not verified'}, which can hold "
                              "their payouts. Open it on Paystack (Subaccounts) and verify it.",
                              "https://dashboard.paystack.com/#/subaccounts")

        for s in settlements:
            if s.get("status") == "failed" and once("settlement_failed", str(s.get("id"))):
                findings += 1
                amount = Decimal(s.get("total_amount") or 0) / 100
                when = (s.get("settlement_date") or "")[:10]
                _admin_payout(f"Payout failed: {name}, ₦{amount:,.2f}",
                              f"Paystack couldn't pay {name} ({host.email}) ₦{amount:,.2f} on {when} "
                              f"(subaccount {code}). Usually wrong or closed bank details.",
                              "https://dashboard.paystack.com/#/payouts")
                _send(host.email, "Your Nexivo payout didn't go through", "emails/autopilot_payout_alert.html", {
                    "headline": "Your payout didn't go through", "name": host.first_name or name,
                    "message": f"Paystack tried to send you ₦{amount:,.2f} on {when}, but your bank didn't accept "
                               "it. Please check your bank details. Once they're right, the money is sent again. "
                               "Our payments team has been told and is following up.",
                    "action_url": f"{SITE}/auth/setup-bank/", "action_label": "Check my bank details",
                })

        # Sales more than 3 days old should be covered by successful payouts.
        due = paid.filter(paid_at__lte=now - timedelta(days=3))
        if due.exists():
            first = min(due.values_list("paid_at", flat=True)).date()
            expected = sum((p.host_payout_amount for p in due), Decimal("0"))
            settled = sum((Decimal(s.get("total_amount") or 0) / 100 for s in settlements
                           if s.get("status") == "success" and (s.get("settlement_date") or "")[:10] >= first.isoformat()),
                          Decimal("0"))
            in_flight = any(s.get("status") in ("pending", "processing") for s in settlements)
            if not in_flight and settled < expected * Decimal("0.9") - 100:
                if once("payout_gap", f"{code}:{now.date().isoformat()}"):
                    findings += 1
                    _admin_payout(f"Payout may be missing: {name}",
                                  f"{name} ({host.email}) should have received about ₦{expected:,.2f} for sales "
                                  f"since {first:%d %b}, but Paystack shows ₦{settled:,.2f} paid out to "
                                  f"subaccount {code}. Check the subaccount and its payouts on Paystack.",
                                  "https://dashboard.paystack.com/#/payouts")
    return f"{findings} finding(s)"


def _admin_payout(headline, message, url):
    for to in alert_recipients():
        _send(to, f"💸 {headline}", "emails/autopilot_payout_alert.html", {
            "headline": headline, "name": "Nexora", "message": message,
            "action_url": url, "action_label": "Open Paystack",
        })
