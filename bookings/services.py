"""
Booking/checkout business logic, kept out of views and serializers so it
can be reused by the API, admin actions, and (later) background tasks for
expiring stale reservations.
"""

import logging
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import F
from django.utils import timezone

from bookings.models import Booking, BookingItem
from core.models import PlatformSettings
from events.models import Event, TicketType

logger = logging.getLogger("nexivo")

RESERVATION_WINDOW_MINUTES = 15

# Paystack's fee: 1.5% + ₦100 flat (capped at ₦2000)
PAYSTACK_PERCENT = Decimal("1.5")
PAYSTACK_FIXED = Decimal("100")
PAYSTACK_CAP = Decimal("2000")


# Hosts outside Nigeria (charged in their own currency). Set slightly above the
# gateways' headline rates so foreign-card surcharges are covered and the
# platform never pays a buyer's card fee out of its 5%.
FLUTTERWAVE_PERCENT = Decimal("3.8")
STRIPE_PERCENT = Decimal("4.4")
# Stripe's fixed per-charge fee, roughly 30 US cents, in each currency.
STRIPE_FIXED = {
    "USD": "0.30", "GBP": "0.20", "EUR": "0.25", "CAD": "0.30", "AUD": "0.30", "NZD": "0.30",
    "CHF": "0.30", "SEK": "1.80", "NOK": "2.00", "DKK": "1.80", "PLN": "1.00", "CZK": "7.00",
    "RON": "1.00", "SGD": "0.50", "HKD": "2.35", "JPY": "40", "AED": "1.00", "MXN": "3.00",
    "BRL": "1.00", "THB": "10.00", "MYR": "1.00",
}


def calculate_processing_fee(subtotal: Decimal, currency: str = "NGN", provider: str = "paystack") -> Decimal:
    """
    Card-processing fee added to the customer's bill:
    - Naira (Paystack): 1.5% + ₦100, capped at ₦2,000
    - Flutterwave (GHS, KES, ZAR…): 3.8%
    - Stripe (GBP, EUR, USD…): 4.4% + about 30 US cents in that currency
    Nexivo's 5% commission is taken from the organizer's payout — not charged to the customer.
    """
    if subtotal <= 0:
        return Decimal("0.00")
    if currency != "NGN":
        from core.regions import ZERO_DECIMAL
        if provider == "stripe":
            fee = subtotal * STRIPE_PERCENT / Decimal("100") + Decimal(STRIPE_FIXED.get(currency, "0"))
        else:
            fee = subtotal * FLUTTERWAVE_PERCENT / Decimal("100")
        step = Decimal("1") if currency in ZERO_DECIMAL else Decimal("0.01")
        return fee.quantize(step, rounding="ROUND_UP")
    paystack_fee = (subtotal * PAYSTACK_PERCENT / Decimal("100")) + PAYSTACK_FIXED
    paystack_fee = min(paystack_fee, PAYSTACK_CAP)

    return paystack_fee.quantize(Decimal("0.01"))


def event_money(event):
    """(currency, payout provider) for an event, from its host's country."""
    from core.regions import currency_for, provider_for
    profile = getattr(event.host, "host_profile", None)
    country = getattr(profile, "country_code", "NG") or "NG"
    return currency_for(country), (provider_for(country) or "paystack")


def apply_coupon(coupon, subtotal: Decimal) -> Decimal:
    """Returns the discount amount (not the resulting total) for a given coupon."""
    if coupon.discount_type == coupon.DiscountType.PERCENTAGE:
        discount = (subtotal * coupon.discount_value) / Decimal("100")
        if coupon.max_discount_amount:
            discount = min(discount, coupon.max_discount_amount)
    else:
        discount = coupon.discount_value
    return min(discount, subtotal)


def release_ticket_stock(ticket_type_id, count):
    """
    Give `count` tickets back to a ticket type's pool, clamped so remaining can
    never exceed quantity_total.

    Lives here rather than on the model so inventory handling stays in one
    place. The clamp matters: without it a double-release (a booking expired
    and later cancelled, a replayed webhook, a manual admin fix) would inflate
    remaining past the real stock and let the event oversell. Two plain UPDATEs
    keep the SQL trivial on every backend.
    """
    if not ticket_type_id or count <= 0:
        return
    rows = TicketType.objects.filter(pk=ticket_type_id)
    rows.update(quantity_remaining=F("quantity_remaining") + count)
    rows.filter(quantity_remaining__gt=F("quantity_total")).update(
        quantity_remaining=F("quantity_total")
    )


def _reclaim_abandoned_inventory():
    """
    Best-effort inventory cleanup run just before a checkout.

    Every PENDING booking holds its tickets for RESERVATION_WINDOW_MINUTES.
    expire_stale_bookings() is meant to hand those tickets back when the
    customer never pays, but on a host with no always-on worker that scheduled
    task may never fire — abandoned checkouts then hold stock forever until the
    event reports itself sold out and nobody can buy.

    Two rules keep this from ever harming a real purchase:
      * It only runs when we are NOT already inside a transaction, so the
        cleanup commits or rolls back entirely on its own. Swallowing a
        database error inside someone else's atomic block leaves that
        transaction unusable and turns a recoverable hiccup into a 500.
      * Any failure is logged and ignored. Cleanup is an optimisation; the
        purchase must go through regardless.
    """
    if connection.in_atomic_block:
        return

    try:
        released = expire_stale_bookings()
        if released:
            logger.info("Checkout reclaimed %s abandoned reservation(s).", released)
    except Exception:
        logger.exception("Inventory reclaim before checkout failed; continuing with checkout.")


def create_booking(*, customer, event_id, items, coupon_code=None, affiliate_code=None, **kwargs):
    """
    items: list of {"ticket_type_id": <uuid>, "quantity": <int>}

    Frees inventory held by abandoned checkouts, then creates the booking
    itself inside a single transaction (see _create_booking_atomic).
    """
    _reclaim_abandoned_inventory()
    return _create_booking_atomic(
        customer=customer,
        event_id=event_id,
        items=items,
        coupon_code=coupon_code,
        affiliate_code=affiliate_code,
        **kwargs,
    )


@transaction.atomic
def _create_booking_atomic(*, customer, event_id, items, coupon_code=None, affiliate_code=None, **kwargs):
    """
    Locks each TicketType row (select_for_update) to prevent oversell under
    concurrent checkouts, validates sales windows/limits, computes fees, and
    creates a PENDING booking with inventory provisionally reserved.
    The caller (view) is responsible for kicking off payment initialization
    immediately after; if payment never completes, expire_stale_bookings()
    releases the reservation.
    """
    if not items:
        raise ValidationError("At least one ticket item is required.")

    event = Event.objects.select_related("host").get(pk=event_id)
    if event.status != Event.Status.PUBLISHED:
        raise ValidationError("This event is not open for booking.")
    if event.is_past:
        raise ValidationError("This event has already ended.")

    now = timezone.now()
    subtotal = Decimal("0")
    booking_items_data = []

    for item in items:
        ticket_type = (
            TicketType.objects.select_for_update()
            .get(pk=item["ticket_type_id"], event=event)
        )
        quantity = int(item["quantity"])

        # Each condition raises its own message. "Sold out" and "sales have
        # closed" need different responses from the customer and from the
        # host, and a single catch-all message hides which one happened.
        if quantity < 1:
            raise ValidationError(f"Invalid quantity for {ticket_type.name}.")
        if quantity > ticket_type.max_per_order:
            raise ValidationError(
                f"Maximum {ticket_type.max_per_order} tickets allowed per order for {ticket_type.name}."
            )
        if not ticket_type.is_active:
            raise ValidationError(f"{ticket_type.name} is no longer available.")
        if ticket_type.sales_start and now < ticket_type.sales_start:
            raise ValidationError(f"Sales for {ticket_type.name} have not opened yet.")
        if ticket_type.sales_end and now > ticket_type.sales_end:
            raise ValidationError(f"Sales for {ticket_type.name} have closed.")
        if ticket_type.quantity_remaining <= 0:
            raise ValidationError(f"{ticket_type.name} is sold out.")
        if quantity > ticket_type.quantity_remaining:
            raise ValidationError(
                f"Only {ticket_type.quantity_remaining} {ticket_type.name} ticket(s) remaining."
            )

        line_total = ticket_type.current_price * quantity
        subtotal += line_total
        booking_items_data.append((ticket_type, quantity, ticket_type.current_price, line_total))

    coupon = None
    discount_amount = Decimal("0")
    if coupon_code:
        from coupons.services import validate_and_lock_coupon
        coupon = validate_and_lock_coupon(code=coupon_code, event=event, customer=customer, subtotal=subtotal)
        discount_amount = apply_coupon(coupon, subtotal)

    discounted_subtotal = subtotal - discount_amount
    currency, provider = event_money(event)
    processing_fee = calculate_processing_fee(discounted_subtotal, currency, provider)
    total_amount = discounted_subtotal + processing_fee

    booking = Booking.objects.create(
        customer=customer,
        event=event,
        subtotal=subtotal,
        discount_amount=discount_amount,
        processing_fee=processing_fee,
        total_amount=total_amount,
        currency=currency,
        coupon=coupon,
        reserved_until=timezone.now() + timezone.timedelta(minutes=RESERVATION_WINDOW_MINUTES),
        customer_name=f"{customer.first_name} {customer.last_name}".strip() or customer.username,
        customer_email=customer.email,
        customer_phone=customer.phone_number,
        affiliate_code=affiliate_code or '',
    )

    for ticket_type, quantity, unit_price, line_total in booking_items_data:
        BookingItem.objects.create(
            booking=booking, ticket_type=ticket_type, quantity=quantity,
            unit_price=unit_price, line_total=line_total,
        )
        ticket_type.reserve(quantity)

    if coupon:
        coupon.times_used = coupon.times_used + 1
        coupon.save(update_fields=["times_used"])

    return booking


@transaction.atomic
def confirm_booking(booking: Booking, force_resend: bool = False):
    """
    Called once payment is verified successful. Generates individual Ticket
    rows (one per unit purchased) and marks the booking confirmed. Idempotent:
    safe to call more than once for the same booking (e.g. webhook retries).

    force_resend=True re-sends the confirmation email for a booking that is
    already confirmed, without re-issuing tickets or double-counting the sale.
    Defaults off, so existing callers (webhook, admin action) are unaffected.
    """
    from tickets.services_ticketing import generate_tickets_for_booking

    # Lock the booking too, so the idempotency check below is a real check
    # and not a race. Belt and braces: the payment row is already locked on
    # the webhook/redirect path, but the admin's force-confirm action comes
    # in here directly.
    booking = Booking.objects.select_for_update().get(pk=booking.pk)

    if booking.status == Booking.Status.CONFIRMED:
        if force_resend:
            # Deliberate resend from the admin: force_resend bypasses the
            # already-sent guard, which is the whole point of the action.
            try:
                from notifications.tasks import queue_booking_confirmation
                queue_booking_confirmation(booking, force_resend=True)
                logger.info("Queued ticket email resend for %s", booking.booking_reference)
            except Exception as e:
                logger.error("Failed to queue booking confirmation resend: %s", e)
        return booking

    booking.status = Booking.Status.CONFIRMED
    booking.confirmed_at = timezone.now()
    booking.save(update_fields=["status", "confirmed_at"])

    generate_tickets_for_booking(booking)

    if not booking.is_complimentary:
        Event.objects.filter(pk=booking.event_id).update(
            tickets_sold_count=F("tickets_sold_count") + booking.ticket_count
        )

    # Hand the confirmation email to the background worker. Building the
    # ticket PDFs and calling the mail provider took seconds inside this
    # request, and with two web workers that was the site's throughput limit.
    # Queued after commit, and idempotent, so it cannot send twice.
    try:
        from notifications.tasks import queue_booking_confirmation
        queue_booking_confirmation(booking)
    except Exception as e:
        logger.error("Failed to queue booking confirmation email: %s", e)

    # Tell the host about the sale (once per booking; not for complimentary).
    if not booking.is_complimentary:
        try:
            from notifications.tasks import queue_host_sale_alert
            queue_host_sale_alert(booking)
        except Exception as e:
            logger.error("Failed to queue host sale alert: %s", e)

    # Credit marketer commission if event was referred
    try:
        from marketers.services import credit_marketer_commission
        nexivo_cut = booking.subtotal * Decimal('0.08')
        credit_marketer_commission(booking, nexivo_cut)
    except Exception as e:
        logger.error("Marketer commission failed: %s", e)

    # Credit affiliate commission if booking came via affiliate link
    try:
        affiliate_code = getattr(booking, 'affiliate_code', None)
        if affiliate_code:
            from affiliates.services import credit_affiliate_commission
            credit_affiliate_commission(booking, affiliate_code)
    except Exception as e:
        logger.error("Affiliate commission failed: %s", e)

    return booking


@transaction.atomic
def cancel_booking(booking: Booking, reason: str = ""):
    """Releases reserved/sold inventory back to the pool and marks booking cancelled."""
    if booking.status in (Booking.Status.CANCELLED, Booking.Status.REFUNDED):
        return booking

    for item in booking.items.all():
        release_ticket_stock(item.ticket_type_id, item.quantity)

    booking.status = Booking.Status.CANCELLED
    booking.cancelled_at = timezone.now()
    booking.cancellation_reason = reason
    booking.save(update_fields=["status", "cancelled_at", "cancellation_reason"])
    return booking


def expire_stale_bookings():
    """
    Releases inventory for PENDING bookings whose reservation window has
    lapsed without payment, and marks them EXPIRED. Returns how many were
    released.

    Each booking is handled in its own transaction, and the booking row is
    re-read under lock inside it, so a payment confirming at the same moment
    cannot have its tickets taken away. A booking that fails is logged and
    skipped — one bad row must not stop the rest from being freed, and because
    the try sits outside the atomic block the failed savepoint rolls back
    cleanly and the connection stays usable.
    """
    stale_ids = list(
        Booking.objects.filter(
            status=Booking.Status.PENDING, reserved_until__lt=timezone.now()
        ).values_list("pk", flat=True)
    )

    count = 0
    for booking_id in stale_ids:
        try:
            with transaction.atomic():
                locked = (
                    Booking.objects.select_for_update()
                    .filter(pk=booking_id, status=Booking.Status.PENDING)
                    .first()
                )
                if locked is None:
                    continue  # paid, cancelled or already expired since we listed it

                for item in BookingItem.objects.filter(booking=locked):
                    release_ticket_stock(item.ticket_type_id, item.quantity)

                locked.status = Booking.Status.EXPIRED
                locked.save(update_fields=["status"])
                count += 1
        except Exception:
            logger.exception("Could not expire stale booking %s; skipping.", booking_id)

    return count
