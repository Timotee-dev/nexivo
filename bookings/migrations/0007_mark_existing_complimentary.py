"""
Complimentary bookings issued before the is_complimentary flag existed
(notes start "Complimentary — issued by"): flag them, take them back off the
event's tickets_sold_count, and return their tickets to the tier's stock, so
they disappear from the host's view like ones issued from now on. Only
touches unflagged rows, so it can't double-adjust.
"""
from django.db import migrations
from django.db.models import F


def forwards(apps, schema_editor):
    Booking = apps.get_model("bookings", "Booking")
    BookingItem = apps.get_model("bookings", "BookingItem")
    Event = apps.get_model("events", "Event")
    TicketType = apps.get_model("events", "TicketType")

    old = Booking.objects.filter(
        is_complimentary=False,
        total_amount=0,
        notes__startswith="Complimentary — issued by",
    )
    for booking in old:
        items = list(BookingItem.objects.filter(booking=booking))
        count = sum(i.quantity for i in items)
        if booking.status == "confirmed" and count:
            Event.objects.filter(pk=booking.event_id).update(
                tickets_sold_count=F("tickets_sold_count") - count
            )
        for i in items:
            TicketType.objects.filter(pk=i.ticket_type_id).update(
                quantity_remaining=F("quantity_remaining") + i.quantity
            )
        booking.is_complimentary = True
        booking.save(update_fields=["is_complimentary"])


class Migration(migrations.Migration):
    dependencies = [
        ("bookings", "0006_booking_is_complimentary"),
        ("events", "0008_event_host_guide_sent_at_event_results_email_sent_at"),
    ]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
