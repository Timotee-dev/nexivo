"""
Complimentary (free) tickets, issued by a platform super-admin only.

Deliberately not a host feature: an organiser's account can be shared or
compromised, and free tickets issued from it would land on Nexivo to answer
for. So this lives in the Django admin, is limited to superusers, and every
issue is written to the audit log with who did it.

Each recipient gets a real booking (₦0, confirmed), real QR tickets and the
normal ticket email, so the gate scans them like any other ticket and each
QR can only be checked in once. The tickets come out of the chosen tier's
remaining stock, even if that tier is closed to the public.
"""

import re
import secrets
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

EMAIL_RE = re.compile(r"^[^\s@,]+@[^\s@,]+\.[^\s@,]{2,}$")
MAX_PER_RUN = 100


def parse_recipients(text):
    """
    One recipient per line: "Name, email" or "Name, email, quantity".
    Returns a list of (first_name, last_name, email, quantity); raises
    ValidationError naming every bad line so nothing is half-issued.
    """
    recipients, errors = [], []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) not in (2, 3):
            errors.append(f"Line {n}: expected 'Name, email' — got '{line}'")
            continue
        name, email = parts[0], parts[1].lower()
        qty = 1
        if len(parts) == 3:
            if not parts[2].isdigit() or int(parts[2]) < 1:
                errors.append(f"Line {n}: quantity must be a whole number — got '{parts[2]}'")
                continue
            qty = int(parts[2])
        if not name:
            errors.append(f"Line {n}: name is missing")
            continue
        if not EMAIL_RE.match(email):
            errors.append(f"Line {n}: '{email}' is not a valid email")
            continue
        first, _, last = name.partition(" ")
        recipients.append((first, last.strip(), email, qty))
    if errors:
        raise ValidationError(errors)
    if not recipients:
        raise ValidationError("Add at least one recipient.")
    total = sum(r[3] for r in recipients)
    if total > MAX_PER_RUN:
        raise ValidationError(f"At most {MAX_PER_RUN} tickets per run (you entered {total}).")
    return recipients


def _customer_for(email, first, last):
    from accounts.models import User
    user, created = User.objects.get_or_create(
        email=email,
        defaults={
            "first_name": first,
            "last_name": last,
            "username": email.split("@")[0] + "_" + secrets.token_hex(4),
            "role": "customer",
        },
    )
    if not created and not (user.first_name or user.last_name):
        user.first_name, user.last_name = first, last
        user.save(update_fields=["first_name", "last_name"])
    return user


def issue_complimentary_tickets(*, issued_by, ticket_type, recipients, note=""):
    """
    All or nothing: either every recipient gets their tickets or none do.
    Returns the list of confirmed bookings. Emails go out after commit.
    """
    from accounts.models import AuditLog
    from bookings.models import Booking, BookingItem
    from bookings.services import confirm_booking
    from events.models import Event, TicketType

    if not getattr(issued_by, "is_superuser", False):
        raise ValidationError("Only a super-admin can issue complimentary tickets.")

    total = sum(r[3] for r in recipients)
    bookings = []
    with transaction.atomic():
        tt = TicketType.objects.select_for_update().select_related("event").get(pk=ticket_type.pk)
        event = tt.event
        if event.status != Event.Status.PUBLISHED:
            raise ValidationError("The event isn't published.")
        if event.is_past:
            raise ValidationError("The event has already ended.")
        if total > tt.quantity_remaining:
            raise ValidationError(
                f"{tt.name} has only {tt.quantity_remaining} ticket(s) left; you asked for {total}."
            )

        stamp = f"Complimentary — issued by {issued_by.email} on {timezone.now():%d %b %Y %H:%M}"
        if note:
            stamp += f". {note}"

        for first, last, email, qty in recipients:
            customer = _customer_for(email, first, last)
            booking = Booking.objects.create(
                customer=customer,
                event=event,
                subtotal=Decimal("0"),
                discount_amount=Decimal("0"),
                processing_fee=Decimal("0"),
                total_amount=Decimal("0"),
                reserved_until=timezone.now(),
                customer_name=f"{first} {last}".strip(),
                customer_email=email,
                customer_phone=customer.phone_number,
                notes=stamp,
            )
            BookingItem.objects.create(
                booking=booking, ticket_type=tt, quantity=qty,
                unit_price=Decimal("0"), line_total=Decimal("0"),
            )
            tt.reserve(qty)
            tt.refresh_from_db(fields=["quantity_remaining"])
            confirm_booking(booking)  # tickets + email (sent after commit)
            bookings.append(booking)

        AuditLog.objects.create(
            actor=issued_by,
            action=AuditLog.Action.COMPLIMENTARY_ISSUED,
            target_model="Event",
            target_id=str(event.id),
            metadata={
                "event": event.title,
                "ticket_type": tt.name,
                "tickets": total,
                "recipients": [{"name": f"{f} {l}".strip(), "email": e, "quantity": q}
                               for f, l, e, q in recipients],
                "bookings": [b.booking_reference for b in bookings],
                "note": note,
            },
        )
    return bookings
