"""
The Nexora command centre (/nexora/): everything happening on Nexivo, for
the platform owner only. One call returns the whole picture so the page can
draw every chart and table from a single, consistent snapshot.

Money figures come from successful Payments (what Paystack actually took),
plus paid ad campaigns. Complimentary tickets are counted separately and
never as revenue.
"""

from datetime import timedelta
from decimal import Decimal

from django.db.models import Count, F, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone

D0 = Decimal("0")


def _money(v):
    return float(v or D0)


def _daily(qs, date_field, days, **aggs):
    """{date: {agg: value}} for the last `days` days, every day present."""
    start = timezone.localdate() - timedelta(days=days - 1)
    rows = (
        qs.filter(**{f"{date_field}__date__gte": start})
        .annotate(day=TruncDate(date_field))
        .values("day")
        .annotate(**aggs)
        .order_by("day")
    )
    by_day = {r["day"]: r for r in rows}
    out = []
    for i in range(days):
        d = start + timedelta(days=i)
        r = by_day.get(d, {})
        out.append({"date": d.isoformat(), **{k: float(r.get(k) or 0) for k in aggs}})
    return out


def nexora_dashboard(days=30):
    from accounts.models import AuditLog, User
    from ads.models import AdCampaign
    from affiliates.models import AffiliateCommission, AffiliateWithdrawal, EventAffiliate
    from bookings.models import Booking, BookingItem
    from disputes.models import Dispute
    from events.models import Event, TicketType
    from marketers.models import Marketer, MarketerCommission, MarketerWithdrawal
    from payments.models import Payment, Refund
    from payouts.models import Payout
    from tickets.models import Ticket

    now = timezone.now()
    # "1 day" means today (since midnight Lagos time), not the last 24 hours,
    # so every "today" figure on the page agrees.
    since = (timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
             if days == 1 else now - timedelta(days=days))
    today = timezone.localdate()

    paid_all = Payment.objects.filter(status=Payment.Status.SUCCESSFUL)
    # Naira and dollars are never added together: every ₦ figure on the page
    # is Naira-only, and dollar sales get their own block.
    paid = paid_all.filter(currency="NGN")
    paid_foreign = paid_all.exclude(currency="NGN")
    paid_period = paid.filter(paid_at__gte=since)
    real_bookings = Booking.objects.filter(status=Booking.Status.CONFIRMED, is_complimentary=False)
    comp_bookings = Booking.objects.filter(status=Booking.Status.CONFIRMED, is_complimentary=True)
    sold_items = BookingItem.objects.filter(booking__in=real_bookings)
    ads_paid = AdCampaign.objects.filter(paid_at__isnull=False)

    def totals(p):
        a = p.aggregate(gmv=Sum("amount"), cut=Sum("platform_commission_amount"),
                        host=Sum("host_payout_amount"), fees=Sum("booking__processing_fee"),
                        n=Count("id"))
        fees = _money(a["fees"])
        # Paystack's fee is added to the buyer's bill and comes out of the host's
        # split (bearer = subaccount), so hosts actually receive host_share - fees.
        return {"gmv": _money(a["gmv"]), "commission": _money(a["cut"]),
                "paystack_fees": fees, "ticket_value": round(_money(a["gmv"]) - fees, 2),
                "host_share": round(_money(a["host"]) - fees, 2), "payments": a["n"]}

    all_time, period = totals(paid), totals(paid_period)
    # Sales by hosts abroad, one block per currency (never converted or summed).
    foreign = []
    for cur in sorted(set(paid_foreign.values_list("currency", flat=True))):
        q = paid_foreign.filter(currency=cur)
        foreign.append({"currency": cur, "all_time": totals(q), "period": totals(q.filter(paid_at__gte=since))})
    ad_rev_all = _money(ads_paid.aggregate(t=Sum("amount"))["t"])
    ad_rev_period = _money(ads_paid.filter(paid_at__gte=since).aggregate(t=Sum("amount"))["t"])
    marketer_paid_out = _money(MarketerCommission.objects.aggregate(t=Sum("commission_amount"))["t"])

    # ── checkout funnel (payments started in the period) ───────────────
    started = Payment.objects.filter(created_at__gte=since)
    funnel = {s: started.filter(status=s).count() for s in
              ["successful", "abandoned", "failed", "pending", "initialized", "refunded"]}
    funnel_total = started.count()

    # ── events ─────────────────────────────────────────────────────────
    ev_status = {
        "live": Event.objects.filter(status=Event.Status.PUBLISHED, start_datetime__lte=now,
                                     end_datetime__gte=now).count(),
        "upcoming": Event.objects.filter(status__in=[Event.Status.PUBLISHED, Event.Status.UPCOMING],
                                         start_datetime__gt=now).count(),
        "past": Event.objects.filter(end_datetime__lt=now).exclude(
            status__in=[Event.Status.DRAFT, Event.Status.CANCELLED]).count(),
        "draft": Event.objects.filter(status=Event.Status.DRAFT).count(),
        "pending_review": Event.objects.filter(status=Event.Status.PENDING_REVIEW).count(),
        "suspended_or_cancelled": Event.objects.filter(
            status__in=[Event.Status.SUSPENDED, Event.Status.CANCELLED]).count(),
    }

    events = []
    for e in (Event.objects.exclude(status=Event.Status.DRAFT)
              .select_related("host").order_by("-start_datetime")[:60]):
        p = paid.filter(booking__event=e).aggregate(
            gmv=Sum("amount"), cut=Sum("platform_commission_amount"))
        tickets = sold_items.filter(booking__event=e).aggregate(t=Sum("quantity"))["t"] or 0
        comps = BookingItem.objects.filter(booking__in=comp_bookings, booking__event=e) \
            .aggregate(t=Sum("quantity"))["t"] or 0
        checked = Ticket.objects.filter(event=e, status=Ticket.Status.USED).count()
        capacity = TicketType.objects.filter(event=e).aggregate(t=Sum("quantity_total"))["t"] or 0
        state = ("live" if e.start_datetime <= now <= e.end_datetime
                 else "past" if e.end_datetime < now else "upcoming")
        events.append({
            "id": str(e.id), "slug": e.slug, "title": e.title,
            "host": (e.host.get_full_name() or e.host.email) if e.host_id else "",
            "host_email": e.host.email if e.host_id else "",
            "status": e.status, "state": state,
            "start": e.start_datetime.isoformat(),
            "tickets_sold": int(tickets), "complimentary": int(comps),
            "checked_in": checked, "capacity": int(capacity),
            "gmv": _money(p["gmv"]), "commission": _money(p["cut"]),
            "views": getattr(e, "view_count", 0) or 0,
            "image": e.banner_image.url if e.banner_image else None,
            "venue": ", ".join(x for x in [e.venue_name, e.city] if x),
            "end": e.end_datetime.isoformat(),
        })

    # tier breakdown for events still to happen (or happening)
    tiers = []
    for t in (TicketType.objects.filter(event__end_datetime__gte=now)
              .exclude(event__status=Event.Status.DRAFT)
              .select_related("event").order_by("event__start_datetime", "price")):
        sold = sold_items.filter(ticket_type=t).aggregate(q=Sum("quantity"))["q"] or 0
        tiers.append({"event": t.event.title, "tier": t.name, "price": _money(t.price),
                      "sold": int(sold), "left": t.quantity_remaining,
                      "total": t.quantity_total, "open": t.is_active})

    # ── people ────────────────────────────────────────────────────────
    users = {
        "total": User.objects.count(),
        "customers": User.objects.filter(role=User.Role.CUSTOMER).count(),
        "hosts": User.objects.filter(role=User.Role.HOST).count(),
        "admins": User.objects.filter(role=User.Role.SUPER_ADMIN).count(),
        "new_in_period": User.objects.filter(created_at__gte=since).count(),
        "new_today": User.objects.filter(created_at__date=today).count(),
        "marketers": Marketer.objects.count(),
        "affiliates": EventAffiliate.objects.count(),
    }
    buyers = real_bookings.values("customer").distinct().count()
    repeat_buyers = (real_bookings.values("customer").annotate(n=Count("id"))
                     .filter(n__gt=1).count())

    top_hosts = list(
        paid.values("booking__event__host__email", "booking__event__host__first_name",
                    "booking__event__host__last_name")
        .annotate(gmv=Sum("amount"), cut=Sum("platform_commission_amount"), n=Count("id"))
        .order_by("-gmv")[:10]
    )
    top_hosts = [{"name": f"{h['booking__event__host__first_name'] or ''} "
                          f"{h['booking__event__host__last_name'] or ''}".strip()
                          or h["booking__event__host__email"],
                  "email": h["booking__event__host__email"],
                  "gmv": _money(h["gmv"]), "commission": _money(h["cut"]), "sales": h["n"]}
                 for h in top_hosts]

    # ── health: things that need you ───────────────────────────────────
    unsent = real_bookings.filter(confirmation_email_sent_at__isnull=True).count()
    stuck_pending = Payment.objects.filter(
        status__in=[Payment.Status.PENDING, Payment.Status.INITIALIZED],
        created_at__lt=now - timedelta(minutes=30), created_at__gte=now - timedelta(days=2),
    ).count()
    health = {
        "tickets_not_emailed": unsent,
        "payments_pending_over_30min": stuck_pending,
        "flagged_payments": Payment.objects.filter(flagged_for_review=True).count(),
        "open_disputes": Dispute.objects.filter(
            status__in=[Dispute.Status.OPEN, Dispute.Status.UNDER_REVIEW]).count(),
        "ads_awaiting_review": AdCampaign.objects.filter(
            status=AdCampaign.Status.PENDING_REVIEW).count(),
        "events_awaiting_review": ev_status["pending_review"],
        "payouts_held": Payout.objects.filter(status=Payout.Status.HELD).count(),
        "withdrawals_pending": (
            MarketerWithdrawal.objects.filter(status__in=["pending", "processing"]).count()
            + AffiliateWithdrawal.objects.filter(status__in=["pending", "processing"]).count()),
    }

    # ── today ─────────────────────────────────────────────────────────
    paid_today = paid.filter(paid_at__date=today)
    _t = totals(paid_today)
    today_block = {
        "gmv": _t["gmv"],
        "commission": _t["commission"],
        "paystack_fees": _t["paystack_fees"],
        "host_share": _t["host_share"],
        "payments": _t["payments"],
        "tickets": int(BookingItem.objects.filter(
            booking__in=real_bookings, booking__confirmed_at__date=today
        ).aggregate(t=Sum("quantity"))["t"] or 0),
        "checked_in": Ticket.objects.filter(checked_in_at__date=today).count(),
        "signups": users["new_today"],
    }

    # ── the selected period, shaped like "today" for the top of the page ──
    _p = period
    range_block = {
        "gmv": _p["gmv"], "commission": _p["commission"],
        "paystack_fees": _p["paystack_fees"], "host_share": _p["host_share"],
        "payments": _p["payments"],
        "tickets": int(BookingItem.objects.filter(
            booking__in=real_bookings, booking__confirmed_at__gte=since
        ).aggregate(t=Sum("quantity"))["t"] or 0),
        "checked_in": Ticket.objects.filter(checked_in_at__gte=since).count(),
        "signups": users["new_in_period"],
    }

    # ── recent activity ───────────────────────────────────────────────
    recent_payments = [{
        "ref": p.gateway_reference, "email": p.customer.email if p.customer_id else "",
        "event": p.booking.event.title if p.booking_id else "",
        "amount": _money(p.amount), "commission": _money(p.platform_commission_amount),
        "status": p.status, "at": (p.paid_at or p.created_at).isoformat(),
    } for p in Payment.objects.select_related("customer", "booking__event")
        .order_by("-created_at")[:25]]

    recent_signups = [{"email": u.email, "name": u.get_full_name(), "role": u.role,
                       "at": u.created_at.isoformat()}
                      for u in User.objects.order_by("-created_at")[:12]]

    ads = [{"business": a.business_name, "headline": a.headline, "days": a.days,
            "amount": _money(a.amount), "status": a.status,
            "impressions": a.impressions, "clicks": a.clicks,
            "ends": a.ends_at.isoformat() if a.ends_at else None}
           for a in AdCampaign.objects.order_by("-created_at")[:10]]

    complimentary = [{"actor": l.actor.email if l.actor_id else "",
                      "event": l.metadata.get("event"), "tier": l.metadata.get("ticket_type"),
                      "tickets": l.metadata.get("tickets"),
                      "recipients": [r.get("email") for r in l.metadata.get("recipients", [])],
                      "at": l.created_at.isoformat()}
                     for l in AuditLog.objects.filter(action=AuditLog.Action.COMPLIMENTARY_ISSUED)
                     .select_related("actor").order_by("-created_at")[:10]]

    # ── charts ────────────────────────────────────────────────────────
    daily_money = _daily(paid, "paid_at", days, gmv=Sum("amount"),
                         commission=Sum("platform_commission_amount"), payments=Count("id"))
    daily_tickets = _daily(sold_items, "booking__confirmed_at", days, tickets=Sum("quantity"))
    daily_signups = _daily(User.objects.all(), "created_at", days, signups=Count("id"))
    for m, t, s in zip(daily_money, daily_tickets, daily_signups):
        m["tickets"] = t["tickets"]
        m["signups"] = s["signups"]

    revenue_by_event = sorted(
        [{"event": e["title"], "gmv": e["gmv"], "commission": e["commission"]}
         for e in events if e["gmv"]], key=lambda x: -x["gmv"])[:10]

    # money in vs what you keep, month by month (all time)
    from django.db.models.functions import TruncMonth
    monthly = {}
    for r in (paid.annotate(m=TruncMonth("paid_at")).values("m")
              .annotate(gmv=Sum("amount"), cut=Sum("platform_commission_amount"),
                        host=Sum("host_payout_amount")).order_by("m")):
        if r["m"]:
            monthly[r["m"].strftime("%Y-%m")] = {"gmv": _money(r["gmv"]), "commission": _money(r["cut"]),
                                                 "host": _money(r["host"]), "ads": 0.0}
    for r in ads_paid.annotate(m=TruncMonth("paid_at")).values("m").annotate(t=Sum("amount")):
        if r["m"]:
            monthly.setdefault(r["m"].strftime("%Y-%m"), {"gmv": 0.0, "commission": 0.0, "host": 0.0, "ads": 0.0})
            monthly[r["m"].strftime("%Y-%m")]["ads"] = _money(r["t"])
    monthly = [{"month": k, **v} for k, v in sorted(monthly.items())][-12:]

    refunded = _money(Refund.objects.filter(status=Refund.Status.COMPLETED)
                      .aggregate(t=Sum("amount"))["t"])

    return {
        "generated_at": now.isoformat(),
        "period_days": days,
        "money": {
            "all_time": all_time, "period": period,
            "ad_revenue_all_time": ad_rev_all, "ad_revenue_period": ad_rev_period,
            "your_income_all_time": all_time["commission"] + ad_rev_all - marketer_paid_out,
            "your_income_period": period["commission"] + ad_rev_period,
            "marketer_commissions": marketer_paid_out,
            "affiliate_commissions": _money(
                AffiliateCommission.objects.aggregate(t=Sum("commission_amount"))["t"]),
            "refunded": refunded,
            "avg_order": round(all_time["gmv"] / all_time["payments"], 2) if all_time["payments"] else 0,
        },
        "today": today_block,
        "range": range_block,
        "foreign": foreign,
        "tickets": {
            "sold": int(sold_items.aggregate(t=Sum("quantity"))["t"] or 0),
            "sold_period": int(sold_items.filter(booking__confirmed_at__gte=since)
                               .aggregate(t=Sum("quantity"))["t"] or 0),
            "complimentary": int(BookingItem.objects.filter(booking__in=comp_bookings)
                                 .aggregate(t=Sum("quantity"))["t"] or 0),
            "checked_in": Ticket.objects.filter(status=Ticket.Status.USED).count(),
            "buyers": buyers, "repeat_buyers": repeat_buyers,
        },
        "funnel": {"total": funnel_total, **funnel},
        "events_by_status": ev_status,
        "events": events,
        "tiers": tiers,
        "users": users,
        "top_hosts": top_hosts,
        "health": health,
        "recent_payments": recent_payments,
        "recent_signups": recent_signups,
        "ads": ads,
        "complimentary": complimentary,
        "marketers": {
            "count": users["marketers"],
            "commissions": marketer_paid_out,
            "withdrawn": _money(MarketerWithdrawal.objects.filter(status="success")
                                .aggregate(t=Sum("amount"))["t"]),
            "top": [{"name": m.user.get_full_name() or m.user.email, "code": m.referral_code,
                     "earned": _money(m.total_earned)}
                    for m in Marketer.objects.select_related("user").order_by("-total_earned")[:5]],
        },
        "affiliates": {
            "count": users["affiliates"],
            "commissions": _money(AffiliateCommission.objects.aggregate(t=Sum("commission_amount"))["t"]),
            "top": [{"name": a.affiliate_name or (a.affiliate_user.email if a.affiliate_user_id else ""),
                     "event": a.event.title, "earned": _money(a.total_earned)}
                    for a in EventAffiliate.objects.select_related("event", "affiliate_user")
                    .order_by("-total_earned")[:5]],
        },
        "charts": {
            "daily": daily_money,
            "revenue_by_event": revenue_by_event,
            "monthly": monthly,
        },
    }
