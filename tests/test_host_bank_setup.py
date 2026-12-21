"""
Payout account as step 2 of host signup. The point of these tests is that the
step is reachable and that it cannot be used to get paid without being a host.
"""
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import HostProfile

User = get_user_model()


def auth(user):
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return c


class BankSetupPageTest(TestCase):
    def test_page_is_reachable(self):
        resp = self.client.get("/auth/setup-bank/")
        self.assertEqual(resp.status_code, 200)

    def test_page_posts_to_the_existing_bank_api(self):
        html = self.client.get("/auth/setup-bank/").content.decode()
        self.assertIn("/static/js/payout.js", html)
        self.assertIn("/auth/host-profile/bank-account/", open("static/js/payout.js").read())
        self.assertIn('id="payout-country"', html)

    def test_page_offers_a_way_past_it(self):
        """A host who is only running free events must not be trapped here."""
        html = self.client.get("/auth/setup-bank/").content.decode()
        self.assertIn("/dashboard/host/", html)


class BankSubmissionTest(TestCase):
    def setUp(self):
        self.host = User.objects.create_user(
            email="newhost@nexivo.test", password="pass",
            username="newhost", role=User.Role.HOST,
        )

    def test_host_can_submit_bank_details(self):
        resp = auth(self.host).post("/api/v1/auth/host-profile/bank-account/", {
            "bank_name": "Guaranty Trust Bank", "bank_code": "058",
            "account_number": "0123456789",
        }, format="json")
        # Paystack can't be reached in tests, so the host is told it failed
        # (not "in progress") — but the details are still saved for a retry.
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Paystack could not verify", resp.json()["detail"])
        profile = HostProfile.objects.get(user=self.host)
        self.assertEqual(profile.bank_code, "058")
        self.assertFalse(profile.bank_details_verified)

    def test_a_customer_cannot_submit_bank_details(self):
        customer = User.objects.create_user(
            email="cust@nexivo.test", password="pass",
            username="cust", role=User.Role.CUSTOMER,
        )
        resp = auth(customer).post("/api/v1/auth/host-profile/bank-account/", {
            "bank_name": "Guaranty Trust Bank", "bank_code": "058",
            "account_number": "0123456789",
        }, format="json")
        self.assertEqual(resp.status_code, 403)

    def test_signed_out_visitor_cannot_submit_bank_details(self):
        resp = APIClient().post("/api/v1/auth/host-profile/bank-account/", {
            "bank_name": "Guaranty Trust Bank", "bank_code": "058",
            "account_number": "0123456789",
        }, format="json")
        self.assertIn(resp.status_code, (401, 403))

    def test_account_number_is_not_stored_in_the_clear(self):
        auth(self.host).post("/api/v1/auth/host-profile/bank-account/", {
            "bank_name": "Guaranty Trust Bank", "bank_code": "058",
            "account_number": "0123456789",
        }, format="json")
        from django.db import connection
        table = HostProfile._meta.db_table
        with connection.cursor() as cur:
            cur.execute(f"SELECT account_number FROM {table}")  # noqa: S608 - table name from the model
            rows = cur.fetchall()
        self.assertEqual(len(rows), 1, "expected exactly one host profile")
        stored = rows[0][0]
        self.assertIsNotNone(stored)
        self.assertNotEqual(stored, "0123456789", "account number is stored in the clear")
        self.assertTrue(stored.startswith("enc:"))
        # And it still reads back correctly through the decrypting accessor,
        # which is what the payment gateways must use.
        profile = HostProfile.objects.get(user=self.host)
        self.assertEqual(profile.decrypted_account_number, "0123456789")

    def test_both_gateways_send_the_decrypted_account_number(self):
        """Paystack decrypted it, Flutterwave sent the ciphertext."""
        auth(self.host).post("/api/v1/auth/host-profile/bank-account/", {
            "bank_name": "Guaranty Trust Bank", "bank_code": "058",
            "account_number": "0123456789",
        }, format="json")
        profile = HostProfile.objects.get(user=self.host)

        from payments.gateways.flutterwave import FlutterwaveClient
        from payments.gateways.paystack import PaystackClient

        for client_cls in (PaystackClient, FlutterwaveClient):
            sent = {}
            client = client_cls.__new__(client_cls)
            client._request = lambda method, path, json=None, **kw: (
                sent.update(json or {}) or {"data": {}}
            )
            try:
                client.create_subaccount(host_profile=profile)
            except Exception:
                pass  # the fake response shape is not what matters here
            self.assertEqual(
                sent.get("account_number"), "0123456789",
                f"{client_cls.__name__} sent the wrong account number",
            )
