"""The /nexora/ command centre: super-admin only, and the numbers add up."""
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from bookings.complimentary import issue_complimentary_tickets, parse_recipients
from bookings.models import Booking
from bookings.services import confirm_booking, create_booking
from payments.models import Payment
from tests.test_bookings_payments import make_setup
from tests.test_events import auth_client

URL = "/api/v1/analytics/nexora/"


class NexoraTest(TestCase):
    def setUp(self):
        self.host, self.cust, self.event, self.tt = make_setup()
        self.tt.price = Decimal("3500"); self.tt.is_free = False; self.tt.save()
        self.admin = User.objects.create_superuser(email="boss@t.test", password="pass", username="boss")
        b = create_booking(customer=self.cust, event_id=self.event.id,
                           items=[{"ticket_type_id": self.tt.id, "quantity": 2}])
        with patch("notifications.channels.email_channel.send_email", return_value=(True, None)):
            confirm_booking(b)
            issue_complimentary_tickets(issued_by=self.admin, ticket_type=self.tt,
                                        recipients=parse_recipients("Ada Obi, ada@t.test"))
        Payment.objects.create(
            booking=b, customer=self.cust, gateway="paystack", gateway_reference=b.booking_reference,
            status=Payment.Status.SUCCESSFUL, amount=Decimal("7305"),
            platform_commission_percent=Decimal("5"), platform_commission_amount=Decimal("365.25"),
            host_payout_amount=Decimal("6939.75"), paid_at=timezone.now())

    def test_only_super_admins_get_it(self):
        self.assertEqual(self.client.get(URL).status_code, 401)
        self.assertEqual(auth_client(self.host).get(URL).status_code, 403)
        self.assertEqual(auth_client(self.cust).get(URL).status_code, 403)
        self.assertEqual(auth_client(self.admin).get(URL).status_code, 200)

    def test_numbers(self):
        d = auth_client(self.admin).get(URL + "?days=7").json()
        self.assertEqual(d["money"]["all_time"]["gmv"], 7305.0)
        self.assertEqual(d["money"]["all_time"]["commission"], 365.25)
        self.assertEqual(d["tickets"]["sold"], 2)            # complimentary not counted as sold
        self.assertEqual(d["tickets"]["complimentary"], 1)
        self.assertEqual(d["today"]["payments"], 1)
        # today: your 5% separate from Paystack's fee; hosts get the rest
        b = Booking.objects.get(booking_reference=Payment.objects.get().gateway_reference)
        fee = float(b.processing_fee)
        self.assertGreater(fee, 0)
        self.assertEqual(d["today"]["gmv"], 7305.0)
        self.assertEqual(d["today"]["commission"], 365.25)
        self.assertEqual(d["today"]["paystack_fees"], fee)
        self.assertAlmostEqual(d["today"]["host_share"], 6939.75 - fee, places=2)
        self.assertAlmostEqual(d["today"]["commission"] + d["today"]["paystack_fees"]
                               + d["today"]["host_share"], d["today"]["gmv"], places=2)
        self.assertEqual(d["money"]["all_time"]["paystack_fees"], fee)
        # the top row follows the period buttons
        self.assertEqual(d["range"]["gmv"], 7305.0)
        self.assertEqual(d["range"]["tickets"], 2)
        d1 = auth_client(self.admin).get(URL + "?days=1").json()
        self.assertEqual(d1["range"]["gmv"], d1["today"]["gmv"])
        self.assertEqual(len(d["charts"]["daily"]), 7)
        ev = next(e for e in d["events"] if e["id"] == str(self.event.id))
        self.assertEqual((ev["tickets_sold"], ev["complimentary"]), (2, 1))
        self.assertEqual(d["complimentary"][0]["recipients"], ["ada@t.test"])

    def test_page_renders(self):
        r = self.client.get("/nexora/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"command centre", r.content)


class LoginLoopTest(TestCase):
    """A super-admin logged into Django admin must still see the website login form."""
    def test_admin_session_does_not_skip_login(self):
        admin = User.objects.create_superuser(email="boss2@t.test", password="pass", username="boss2")
        self.client.force_login(admin)
        r = self.client.get("/auth/login/?next=/nexora/")
        self.assertEqual(r.status_code, 200)

    def test_signed_out_nexora_shows_sign_in(self):
        self.assertIn(b"/auth/login/?next=/nexora/", self.client.get("/nexora/").content)
