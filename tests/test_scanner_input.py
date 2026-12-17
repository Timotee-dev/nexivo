"""Typed codes at the gate: formatting is forgiven, wrong characters are not."""
from django.test import TestCase
from unittest.mock import patch

from bookings.models import Booking
from bookings.services import confirm_booking, create_booking
from tickets.models import Ticket
from tickets.scanning import _normalise_typed_code, process_scan
from tests.test_bookings_payments import make_setup


class TypedCodeTest(TestCase):
    def test_normalise(self):
        self.assertEqual(_normalise_typed_code(" nxv 7f22-89a5a5f1d9a701f4 "), "NXV7F2289A5A5F1D9A701F4")
        self.assertEqual(_normalise_typed_code("7F2289A5A5F1D9A701F4"), "NXV7F2289A5A5F1D9A701F4")
        self.assertEqual(_normalise_typed_code("NXV"), "NXV")          # incomplete stays as typed
        self.assertEqual(_normalise_typed_code("12345678"), "12345678")  # barcodes untouched

    def test_scan_accepts_sloppy_formatting_but_not_wrong_characters(self):
        host, cust, event, tt = make_setup()
        b = create_booking(customer=cust, event_id=event.id, items=[{"ticket_type_id": tt.id, "quantity": 1}])
        with patch("notifications.channels.email_channel.send_email", return_value=(True, None)):
            confirm_booking(b)
        t = Ticket.objects.get(booking_item__booking=b)
        wrong = t.ticket_code[:-1] + ("0" if t.ticket_code[-1] != "0" else "1")
        self.assertEqual(process_scan(event=event, code=wrong, scanned_by=None)["result"], "invalid")
        sloppy = " " + t.ticket_code.lower()[3:6] + " " + t.ticket_code.lower()[6:] + " "
        self.assertEqual(process_scan(event=event, code=sloppy, scanned_by=None)["result"], "success")


class ScannerPageTest(TestCase):
    def test_scanner_page_has_camera_and_door_link(self):
        host, cust, event, tt = make_setup()
        html = self.client.get(f"/dashboard/scanner/{event.id}/").content.decode()
        self.assertIn('id="scan-video"', html)
        self.assertIn("jsQR", html)
        self.assertIn(f"/checkin/{event.slug}/", html)
