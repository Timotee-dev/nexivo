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
        self.assertIn("const eventSlug = 'test", html)   # slug is filled in (JS-escaped)
        self.assertIn("peek", html)

    def test_peek_does_not_use_up_the_ticket(self):
        """A buyer scanning their own QR with a phone camera must not burn it."""
        payload = build_qr_payload(self.ticket.ticket_code).split("/checkin/verify/")[-1].rstrip("/")
        url = f"/api/v1/tickets/public-scan/{self.event.slug}/"
        for _ in range(2):
            r = self.client.post(url, {"code": payload, "peek": True}, content_type="application/json")
            self.assertEqual(r.json()["result"], "valid")
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, Ticket.Status.VALID)
        self.assertFalse(TicketScanLog.objects.exists())
        # the gate still checks it in for real
        r = self.client.post(url, {"code": payload}, content_type="application/json")
        self.assertEqual(r.json()["result"], "success")


class WithdrawalSafetyTest(TransactionTestCase):
    """A wallet can't be paid out twice, and affiliate payout accounts can't be hijacked."""

    def setUp(self):
        from accounts.models import User
        from affiliates.models import EventAffiliate
        self.host, self.cust, self.event, self.tt = make_setup()
        self.aff = EventAffiliate.objects.create(
            event=self.event, host=self.host, affiliate_name="Ada", referral_code="ADA1",
            commission_rate=Decimal("10"), wallet_balance=Decimal("5000"),
            paystack_recipient_code="RCP_real", account_number="0123456789", bank_code="058")

    def test_cannot_overwrite_saved_affiliate_bank(self):
        r = self.client.post(f"/api/v1/affiliates/{self.aff.id}/bank-account/",
                             {"bank_code": "058", "account_number": "9999999999"},
                             content_type="application/json")
        self.assertEqual(r.status_code, 403)
        self.aff.refresh_from_db()
        self.assertEqual(self.aff.paystack_recipient_code, "RCP_real")

    def test_failed_transfer_gives_money_back_and_success_takes_it_once(self):
        from unittest.mock import MagicMock
        url = f"/api/v1/affiliates/{self.aff.id}/withdraw/"
        fail = MagicMock(); fail.json.return_value = {"status": False, "message": "Insufficient balance"}
        with patch("affiliates.views.requests.post", return_value=fail):
            self.client.post(url, {"amount": "5000"}, content_type="application/json")
        self.aff.refresh_from_db()
        self.assertEqual(self.aff.wallet_balance, Decimal("5000"))
        ok = MagicMock(); ok.json.return_value = {"status": True, "data": {"transfer_code": "TRF_1"}}
        with patch("affiliates.views.requests.post", return_value=ok):
            self.client.post(url, {"amount": "5000"}, content_type="application/json")
            r = self.client.post(url, {"amount": "5000"}, content_type="application/json")
        self.assertEqual(r.status_code, 400)          # second one: nothing left
        self.aff.refresh_from_db()
        self.assertEqual(self.aff.wallet_balance, Decimal("0"))
        self.assertEqual(self.aff.total_withdrawn, Decimal("5000"))


class NoSplitNoPaymentTest(TransactionTestCase):
    def test_host_without_payout_account_cannot_price_or_sell(self):
        from accounts.models import HostProfile, User
        from events.models import TicketType
        from tests.test_events import auth_client
        host, cust, event, tt = make_setup()
        hp = host.host_profile
        hp.paystack_subaccount_code = ""; hp.bank_details_verified = False; hp.can_sell_paid_tickets = False
        hp.save()
        # editing a free ticket into a paid one is blocked
        r = auth_client(host).patch(f"/api/v1/events/ticket-types/{tt.id}/", {"price": "3500", "is_free": False},
                                    format="json")
        self.assertIn(r.status_code, (403, 404))
        tt.refresh_from_db()
        self.assertEqual(tt.price, 0)
        # and if a paid ticket slipped through anyway, checkout refuses instead of taking money with no split
        TicketType.objects.filter(pk=tt.pk).update(price=Decimal("3500"), is_free=False)
        r = auth_client(cust).post("/api/v1/bookings/checkout/", {
            "event_id": str(event.id), "gateway": "paystack",
            "items": [{"ticket_type_id": str(tt.id), "quantity": 1}]}, format="json")
        self.assertEqual(r.status_code, 400, r.content)
        tt.refresh_from_db()
        self.assertEqual(tt.quantity_remaining, 10)     # reserved stock given back
