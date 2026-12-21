"""Hosts from anywhere: right payout provider, right currency, right split."""
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import HostProfile
from bookings.models import Booking
from core.regions import currency_for, payout_options, provider_for
from events.models import TicketType
from payments.models import Payment
from tests.test_bookings_payments import make_setup
from tests.test_events import auth_client

KEYS = dict(PAYSTACK_SECRET_KEY="sk_test_x", FLUTTERWAVE_SECRET_KEY="FLWSECK_x", STRIPE_SECRET_KEY="sk_test_s")


class RegionRulesTest(TestCase):
    def test_rules(self):
        self.assertEqual((provider_for("NG"), currency_for("NG")), ("paystack", "NGN"))
        self.assertEqual((provider_for("GH"), currency_for("GH")), ("flutterwave", "GHS"))
        self.assertEqual((provider_for("KE"), currency_for("KE")), ("flutterwave", "KES"))
        self.assertEqual((provider_for("GB"), currency_for("GB")), ("stripe", "GBP"))
        self.assertEqual((provider_for("DE"), currency_for("DE")), ("stripe", "EUR"))
        self.assertEqual((provider_for("US"), currency_for("US")), ("stripe", "USD"))
        self.assertEqual((provider_for("IN"), currency_for("IN")), (None, "INR"))
        self.assertEqual(provider_for("Nigeria"), "paystack")

    @override_settings(FLUTTERWAVE_SECRET_KEY="", STRIPE_SECRET_KEY="")
    def test_provider_off_without_key(self):
        self.assertFalse(payout_options("GH")["enabled"])
        self.assertFalse(payout_options("US")["enabled"])


@override_settings(**KEYS)
class GlobalHostTest(TestCase):
    def _host_in(self, country, **acct):
        host, cust, event, tt = make_setup()
        hp = host.host_profile
        hp.country_code = country
        hp.paystack_subaccount_code = acct.get("paystack", "")
        hp.flutterwave_subaccount_id = acct.get("flutterwave", "")
        hp.stripe_connect_account_id = acct.get("stripe", "")
        hp.bank_details_verified = True
        hp.save()
        hp.refresh_paid_ticket_eligibility()
        tt.delete()
        tt = TicketType.objects.create(event=event, name="GA", price=Decimal("20"),
                                       is_free=False, quantity_total=50)
        return host, cust, event, tt

    def _checkout(self, cust, event, tt):
        return auth_client(cust).post("/api/v1/bookings/checkout/", {
            "event_id": str(event.id), "gateway": "paystack",   # buyer's choice is ignored
            "items": [{"ticket_type_id": str(tt.id), "quantity": 2}]}, format="json")

    def test_nigeria_unchanged(self):
        host, cust, event, tt = self._host_in("NG", paystack="ACCT_ng")
        self.assertEqual(tt.currency, "NGN")
        with patch("payments.gateways.paystack.PaystackClient.initialize_transaction",
                   return_value={"checkout_url": "https://paystack/x", "raw": {}}) as m:
            r = self._checkout(cust, event, tt)
        self.assertEqual(r.status_code, 201, r.content)
        b = Booking.objects.get()
        self.assertEqual(b.currency, "NGN")
        self.assertEqual(b.processing_fee, Decimal("100.60"))          # 1.5% of ₦40 + ₦100
        self.assertEqual(m.call_args.kwargs["subaccount_code"], "ACCT_ng")

    def test_ghana_host_paid_in_cedis_via_flutterwave(self):
        host, cust, event, tt = self._host_in("GH", flutterwave="RS_gh")
        self.assertEqual((event.currency, tt.currency), ("GHS", "GHS"))
        with patch("payments.gateways.flutterwave.FlutterwaveClient.initialize_transaction",
                   return_value={"checkout_url": "https://flw/x", "raw": {}}) as m:
            r = self._checkout(cust, event, tt)
        self.assertEqual(r.status_code, 201, r.content)
        b = Booking.objects.get()
        p = Payment.objects.get()
        self.assertEqual((b.currency, p.gateway, p.currency), ("GHS", "flutterwave", "GHS"))
        self.assertEqual(b.processing_fee, Decimal("1.52"))            # 3.8% of GH₵40
        kw = m.call_args.kwargs
        self.assertEqual(kw["currency"], "GHS")
        self.assertEqual(kw["subaccount_id"], "RS_gh")
        # host gets total − our 5% − the processing fee
        self.assertEqual(kw["host_amount"], p.host_payout_amount - b.processing_fee)

    def test_uk_host_paid_via_stripe(self):
        host, cust, event, tt = self._host_in("GB", stripe="acct_uk")
        session = MagicMock(url="https://stripe/x", id="cs_123")
        with patch("stripe.checkout.Session.create", return_value=session) as m:
            r = self._checkout(cust, event, tt)
        self.assertEqual(r.status_code, 201, r.content)
        p = Payment.objects.get()
        b = p.booking
        self.assertEqual((p.gateway, p.currency), ("stripe", "GBP"))
        self.assertEqual(b.processing_fee, Decimal("1.96"))            # 4.4% of £40 + £0.20
        self.assertEqual(p.authorization_data["session_id"], "cs_123")
        pi = m.call_args.kwargs["payment_intent_data"]
        self.assertEqual(pi["transfer_data"]["destination"], "acct_uk")
        self.assertEqual(pi["application_fee_amount"],
                         int((p.platform_commission_amount + b.processing_fee) * 100))
        # verification fetches that exact session
        done = MagicMock(status="complete", payment_status="paid", amount_total=int(p.amount * 100),
                         currency="gbp", payment_intent="pi_1", id="cs_123")
        with patch("stripe.checkout.Session.retrieve", return_value=done) as rm:
            from payments.services import verify_and_finalize_payment
            verify_and_finalize_payment(p)
        rm.assert_called_with("cs_123")
        p.refresh_from_db()
        self.assertEqual(p.status, Payment.Status.SUCCESSFUL)

    def test_host_without_provider_account_cannot_take_money(self):
        host, cust, event, tt = self._host_in("GH")          # no Flutterwave subaccount
        r = self._checkout(cust, event, tt)
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Payment.objects.exists())

    def test_free_tickets_need_no_payment_and_no_fee(self):
        host, cust, event, tt = self._host_in("IN")          # no provider at all
        TicketType.objects.filter(pk=tt.pk).update(price=0, is_free=True)
        r = self._checkout(cust, event, tt)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertTrue(r.json()["free"])
        b = Booking.objects.get()
        self.assertEqual((b.status, b.total_amount, b.processing_fee),
                         (Booking.Status.CONFIRMED, Decimal("0"), Decimal("0")))
        self.assertFalse(Payment.objects.exists())

    def test_japan_yen_has_no_cents_at_stripe(self):
        from payments.gateways.stripe_gateway import _minor
        self.assertEqual(_minor(Decimal("3000"), "JPY"), 3000)
        self.assertEqual(_minor(Decimal("12.50"), "GBP"), 1250)

    def test_event_page_shows_local_currency(self):
        host, cust, event, tt = self._host_in("GH", flutterwave="RS_gh")
        event.status = "published"; event.save()
        html = self.client.get(f"/events/{event.slug}/").content.decode()
        self.assertIn('id="event-currency" value="GHS"', html)
        self.assertIn("GH₵20", html)


@override_settings(**KEYS)
class PayoutSetupTest(TestCase):
    def setUp(self):
        self.host, self.cust, self.event, self.tt = make_setup()
        self.hp = self.host.host_profile
        self.hp.paystack_subaccount_code = ""; self.hp.bank_details_verified = False
        self.hp.save()
        self.c = auth_client(self.host)

    def test_country_list_and_switch(self):
        d = self.c.get("/api/v1/auth/payout-country/").json()
        self.assertEqual((d["country"], d["provider"], d["currency"]), ("NG", "paystack", "NGN"))
        self.assertTrue(any(x["code"] == "GH" for x in d["countries"]))
        d = self.c.post("/api/v1/auth/payout-country/", {"country": "GH"}, format="json").json()
        self.assertEqual((d["provider"], d["currency"], d["enabled"]), ("flutterwave", "GHS", True))

    def test_cannot_switch_country_after_paid_sales(self):
        b = Booking.objects.create(customer=self.cust, event=self.event, subtotal=100, total_amount=100,
                                   status=Booking.Status.CONFIRMED, reserved_until=timezone.now())
        r = self.c.post("/api/v1/auth/payout-country/", {"country": "US"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_ghana_bank_creates_flutterwave_subaccount(self):
        self.c.post("/api/v1/auth/payout-country/", {"country": "GH"}, format="json")
        with patch("payments.gateways.flutterwave.FlutterwaveClient._request",
                   return_value={"data": {"id": 777}}) as m:
            r = self.c.post("/api/v1/auth/host-profile/bank-account/",
                            {"bank_name": "GCB Bank", "bank_code": "GH040100", "account_number": "1234567890123"},
                            format="json")
        self.assertEqual(r.status_code, 202, r.content)
        payload = m.call_args.kwargs["json"]
        self.assertEqual(payload["country"], "GH")
        self.assertEqual(payload["account_number"], "1234567890123")
        hp = HostProfile.objects.get(pk=self.hp.pk)
        self.assertEqual(hp.flutterwave_subaccount_id, "777")
        self.assertTrue(hp.can_sell_paid_tickets)
        self.assertFalse(hp.paystack_subaccount_code)

    def test_stripe_onboarding(self):
        self.c.post("/api/v1/auth/payout-country/", {"country": "GB"}, format="json")
        with patch("stripe.Account.create", return_value=MagicMock(id="acct_new")) as mc, \
             patch("stripe.AccountLink.create", return_value=MagicMock(url="https://connect.stripe.com/x")):
            r = self.c.post("/api/v1/auth/stripe/onboard/", {}, format="json")
        self.assertEqual(r.json()["url"], "https://connect.stripe.com/x")
        self.assertEqual(mc.call_args.kwargs["country"], "GB")
        with patch("stripe.Account.retrieve", return_value=MagicMock(charges_enabled=True, payouts_enabled=True)):
            r = self.c.get("/api/v1/auth/stripe/onboard/")
        self.assertTrue(r.json()["ready"])
        self.assertTrue(HostProfile.objects.get(pk=self.hp.pk).can_sell_paid_tickets)

    def test_stripe_country_cannot_use_bank_form(self):
        self.c.post("/api/v1/auth/payout-country/", {"country": "US"}, format="json")
        r = self.c.post("/api/v1/auth/host-profile/bank-account/",
                        {"bank_name": "x", "bank_code": "1", "account_number": "12345678"}, format="json")
        self.assertEqual(r.status_code, 400)


@override_settings(**KEYS)
class NexoraKeepsCurrenciesApartTest(TestCase):
    def test_usd_not_added_to_naira(self):
        from django.utils import timezone
        from analytics.nexora import nexora_dashboard
        host, cust, event, tt = make_setup()
        for cur, amt in (("NGN", "3652.50"), ("USD", "20.76")):
            b = Booking.objects.create(customer=cust, event=event, subtotal=amt, total_amount=amt,
                                       currency=cur, status=Booking.Status.CONFIRMED, reserved_until=timezone.now())
            Payment.objects.create(booking=b, customer=cust, gateway="paystack", gateway_reference=b.booking_reference,
                                   status="successful", amount=Decimal(amt), currency=cur,
                                   platform_commission_percent=5, platform_commission_amount=Decimal(amt) / 20,
                                   host_payout_amount=Decimal(amt) * 19 / 20, paid_at=timezone.now())
        d = nexora_dashboard(30)
        self.assertEqual(d["money"]["all_time"]["gmv"], 3652.5)
        self.assertEqual(d["foreign"][0]["currency"], "USD")
        self.assertEqual(d["foreign"][0]["all_time"]["gmv"], 20.76)


class HostSignupCountryTest(TestCase):
    def test_host_picks_country_at_signup(self):
        r = self.client.get("/api/v1/auth/countries/")
        self.assertTrue(any(c["code"] == "KE" and c["currency"] == "KES" for c in r.json()))
        r = self.client.post("/api/v1/auth/register/", {
            "email": "ama@t.test", "first_name": "Ama", "last_name": "Mensah", "role": "host",
            "country": "GH", "password": "Str0ng!pass99", "password_confirm": "Str0ng!pass99"},
            content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        hp = HostProfile.objects.get(user__email="ama@t.test")
        self.assertEqual(hp.country_code, "GH")

    def test_signup_without_country_defaults_to_nigeria(self):
        r = self.client.post("/api/v1/auth/register/", {
            "email": "tolu@t.test", "first_name": "Tolu", "last_name": "A", "role": "host",
            "password": "Str0ng!pass99", "password_confirm": "Str0ng!pass99"}, content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(HostProfile.objects.get(user__email="tolu@t.test").country_code, "NG")
