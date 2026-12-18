"""
Regression: process_scan uses select_for_update, which only works inside a
transaction. Real requests run in autocommit (no ATOMIC_REQUESTS), so the scan
must open its own transaction. TestCase hides this by wrapping every test in a
transaction, hence TransactionTestCase here.
"""
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase

from bookings.services import confirm_booking, create_booking
from tickets.models import Ticket, TicketScanLog
from tickets.qr import build_qr_payload
from tickets.scanning import process_scan
from tests.test_bookings_payments import make_setup


class ScanOutsideTransactionTest(TransactionTestCase):
    def setUp(self):
        self.host, self.cust, self.event, self.tt = make_setup()
        self.tt.price = Decimal("3500"); self.tt.is_free = False; self.tt.save()
        self.event.status = "published"; self.event.save()
        b = create_booking(customer=self.cust, event_id=self.event.id,
                           items=[{"ticket_type_id": self.tt.id, "quantity": 1}])
        with patch("notifications.channels.email_channel.send_email", return_value=(True, None)):
            confirm_booking(b)
        self.ticket = Ticket.objects.get(booking_item__booking=b)

    def test_process_scan_works_in_autocommit(self):
        r = process_scan(event=self.event, code=build_qr_payload(self.ticket.ticket_code), scanned_by=None)
        self.assertEqual(r["result"], TicketScanLog.Result.SUCCESS)
        r = process_scan(event=self.event, code=build_qr_payload(self.ticket.ticket_code), scanned_by=None)
        self.assertEqual(r["result"], TicketScanLog.Result.DUPLICATE)

    def test_public_scan_endpoint_says_valid(self):
        payload = build_qr_payload(self.ticket.ticket_code).split("/checkin/verify/")[-1].rstrip("/")
        r = self.client.post(f"/api/v1/tickets/public-scan/{self.event.slug}/",
                             {"code": payload}, content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["result"], "success")

    def test_verify_page_has_retry_not_invalid_for_errors(self):
        payload = build_qr_payload(self.ticket.ticket_code).split("/checkin/verify/")[-1]
        html = self.client.get(f"/checkin/verify/{payload}").content.decode()
        self.assertIn("showRetry", html)
        self.assertIn(self.event.slug, html)
