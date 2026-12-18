"""Bank setup: real Paystack error back to the host, admin retry, code fixes."""
from importlib import import_module
from unittest.mock import patch

from django.apps import apps as django_apps
from django.test import TestCase, override_settings

from accounts.models import HostProfile, User
from payments.gateways.base import GatewayError
from tests.test_events import auth_client

URL = "/api/v1/auth/host-profile/bank-account/"
BODY = {"bank_name": "Moniepoint MFB", "bank_code": "50515", "account_number": "1234567890"}


@override_settings(PAYSTACK_SECRET_KEY="sk_test_x", FLUTTERWAVE_SECRET_KEY="", STRIPE_SECRET_KEY="")
class BankSetupTest(TestCase):
    def setUp(self):
        self.host = User.objects.create_user(email="h@t.test", password="p", username="h", role=User.Role.HOST)

    def test_paystack_rejection_is_shown_to_host(self):
        err = GatewayError('Paystack error 400: {"status":false,"message":"Account details are invalid"}')
        with patch("payments.gateways.paystack.PaystackClient.create_subaccount", side_effect=err):
            r = auth_client(self.host).post(URL, BODY, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Account details are invalid", r.json()["detail"])
        self.assertFalse(HostProfile.objects.get(user=self.host).can_sell_paid_tickets)

    def test_success_enables_paid_tickets(self):
        with patch("payments.gateways.paystack.PaystackClient.create_subaccount",
                   return_value={"subaccount_code": "ACCT_ok"}):
            r = auth_client(self.host).post(URL, BODY, format="json")
        self.assertEqual(r.status_code, 202)
        p = HostProfile.objects.get(user=self.host)
        self.assertEqual(p.paystack_subaccount_code, "ACCT_ok")
        self.assertTrue(p.can_sell_paid_tickets)

    def test_admin_retry_action(self):
        p = HostProfile.objects.create(user=self.host, bank_name="Moniepoint MFB",
                                       bank_code="50515", account_number="1234567890")
        admin = User.objects.create_superuser(email="a@t.test", password="p", username="a")
        self.client.force_login(admin)
        with patch("payments.gateways.paystack.PaystackClient.create_subaccount",
                   return_value={"subaccount_code": "ACCT_new"}):
            r = self.client.post("/admin/accounts/hostprofile/",
                                 {"action": "retry_paystack_subaccount", "_selected_action": [str(p.id)]},
                                 follow=True)
        self.assertContains(r, "ACCT_new")
        p.refresh_from_db()
        self.assertTrue(p.can_sell_paid_tickets)

    def test_wrong_codes_fixed_by_migration(self):
        p = HostProfile.objects.create(user=self.host, bank_name="Moniepoint MFB", bank_code="526",
                                       account_number="1234567890")
        mig = import_module("accounts.migrations.0006_fix_wrong_bank_codes")
        mig.forwards(django_apps, None)
        p.refresh_from_db()
        self.assertEqual(p.bank_code, "50515")

    def test_picker_has_right_moniepoint_code(self):
        for page in ["host_bank_setup", "host_bank_account"]:
            html = open(f"templates/frontend/{page}.html").read()
            self.assertIn('value="50515">Moniepoint', html)
            self.assertNotIn('value="526"', html)
