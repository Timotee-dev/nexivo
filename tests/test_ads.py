"""
Advertising. The tests that matter here are the money ones: an advert must
not go live on the strength of a redirect, an underpayment, or a price the
advertiser chose.
"""
import io
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone

from ads.models import AdCampaign

User = get_user_model()


def tiny_image():
    """A 1x1 PNG, enough for an ImageField to accept."""
    png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
        b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    return SimpleUploadedFile("ad.png", png, content_type="image/png")


def submit(client, **overrides):
    payload = {
        "business_name": "Eunice Wears",
        "contact_email": "owner@eunicewears.test",
        "headline": "Plain round neck tees",
        "placement": "both",
        "days": 7,
        "image": tiny_image(),
    }
    payload.update(overrides)
    return client.post("/api/v1/ads/", payload, format="multipart")


@override_settings(ADS_RATE_PER_DAY=2000)
class AdSubmissionTest(TestCase):
    def test_price_is_set_by_the_server(self):
        # Even if the advertiser posts their own amount, the server's price wins.
        resp = submit(self.client, days=7, amount="1")
        self.assertEqual(resp.status_code, 201)
        ad = AdCampaign.objects.get(pk=resp.data["id"])
        self.assertEqual(ad.amount, Decimal("14000"))

    def test_new_advert_is_unpaid_and_not_live(self):
        resp = submit(self.client)
        ad = AdCampaign.objects.get(pk=resp.data["id"])
        self.assertEqual(ad.status, AdCampaign.Status.PENDING_PAYMENT)
        self.assertFalse(ad.is_live)

    def test_advertiser_cannot_publish_itself_by_posting_a_status(self):
        resp = submit(self.client, status="approved")
        ad = AdCampaign.objects.get(pk=resp.data["id"])
        self.assertEqual(ad.status, AdCampaign.Status.PENDING_PAYMENT)

    def test_days_are_bounded(self):
        self.assertEqual(submit(self.client, days=0).status_code, 400)
        self.assertEqual(submit(self.client, days=500).status_code, 400)

    def test_each_advert_gets_its_own_reference(self):
        a = AdCampaign.objects.get(pk=submit(self.client).data["id"])
        b = AdCampaign.objects.get(pk=submit(self.client).data["id"])
        self.assertNotEqual(a.payment_reference, b.payment_reference)


@override_settings(ADS_RATE_PER_DAY=2000)
class AdPaymentVerificationTest(TestCase):
    def setUp(self):
        self.ad = AdCampaign.objects.get(pk=submit(self.client).data["id"])

    def _verify(self):
        return self.client.get(f"/api/v1/ads/verify/?reference={self.ad.payment_reference}")

    @patch("ads.views.get_gateway_client")
    def test_successful_payment_moves_it_to_review_not_live(self, gw):
        gw.return_value.verify_transaction.return_value = {
            "status": "success", "amount": Decimal("14000"),
            "currency": "NGN", "gateway_transaction_id": "1", "raw": {},
        }
        resp = self._verify()
        self.assertEqual(resp.status_code, 200)
        self.ad.refresh_from_db()
        self.assertEqual(self.ad.status, AdCampaign.Status.PENDING_REVIEW)
        # Paid is not published.
        self.assertFalse(self.ad.is_live)

    @patch("ads.views.get_gateway_client")
    def test_a_failed_payment_buys_nothing(self, gw):
        gw.return_value.verify_transaction.return_value = {
            "status": "failed", "amount": Decimal("0"),
            "currency": "NGN", "gateway_transaction_id": "", "raw": {},
        }
        self._verify()
        self.ad.refresh_from_db()
        self.assertEqual(self.ad.status, AdCampaign.Status.PENDING_PAYMENT)

    @patch("ads.views.get_gateway_client")
    def test_underpayment_is_refused(self, gw):
        gw.return_value.verify_transaction.return_value = {
            "status": "success", "amount": Decimal("500"),
            "currency": "NGN", "gateway_transaction_id": "1", "raw": {},
        }
        resp = self._verify()
        self.assertEqual(resp.status_code, 400)
        self.ad.refresh_from_db()
        self.assertEqual(self.ad.status, AdCampaign.Status.PENDING_PAYMENT)

    @patch("ads.views.get_gateway_client")
    def test_verifying_twice_does_not_double_anything(self, gw):
        gw.return_value.verify_transaction.return_value = {
            "status": "success", "amount": Decimal("14000"),
            "currency": "NGN", "gateway_transaction_id": "1", "raw": {},
        }
        self._verify()
        first_paid_at = AdCampaign.objects.get(pk=self.ad.pk).paid_at
        self._verify()
        self.assertEqual(AdCampaign.objects.get(pk=self.ad.pk).paid_at, first_paid_at)

    def test_unknown_reference_is_rejected(self):
        self.assertEqual(self.client.get("/api/v1/ads/verify/?reference=NOPE").status_code, 404)

    @patch("ads.views.get_gateway_client")
    def test_landing_on_the_callback_alone_proves_nothing(self, gw):
        """No gateway confirmation means no state change, however the
        advertiser got back to the site."""
        gw.return_value.verify_transaction.return_value = {
            "status": "pending", "amount": Decimal("0"),
            "currency": "NGN", "gateway_transaction_id": "", "raw": {},
        }
        self._verify()
        self.ad.refresh_from_db()
        self.assertEqual(self.ad.status, AdCampaign.Status.PENDING_PAYMENT)


@override_settings(ADS_RATE_PER_DAY=2000)
class AdVisibilityTest(TestCase):
    def setUp(self):
        self.ad = AdCampaign.objects.get(pk=submit(self.client).data["id"])
        self.admin = User.objects.create_user(
            email="boss@nexivo.test", password="pass",
            username="boss", role=User.Role.SUPER_ADMIN,
        )

    def test_unapproved_adverts_are_not_served(self):
        self.ad.mark_paid()
        resp = self.client.get("/api/v1/ads/live/?placement=home")
        self.assertEqual(resp.data, [])

    def test_approved_advert_is_served(self):
        self.ad.mark_paid()
        self.ad.approve(by=self.admin)
        resp = self.client.get("/api/v1/ads/live/?placement=home")
        self.assertEqual(len(resp.data), 1)
        self.assertEqual(resp.data[0]["business_name"], "Eunice Wears")

    def test_public_payload_hides_contact_details_and_price(self):
        self.ad.mark_paid()
        self.ad.approve(by=self.admin)
        row = self.client.get("/api/v1/ads/live/?placement=home").data[0]
        for leaked in ("contact_email", "contact_phone", "amount", "payment_reference"):
            self.assertNotIn(leaked, row)

    def test_expired_advert_stops_showing(self):
        self.ad.mark_paid()
        self.ad.approve(by=self.admin)
        self.ad.ends_at = timezone.now() - timezone.timedelta(minutes=1)
        self.ad.save(update_fields=["ends_at"])
        self.assertEqual(self.client.get("/api/v1/ads/live/?placement=home").data, [])

    def test_placement_is_respected(self):
        self.ad.placement = AdCampaign.Placement.EVENTS
        self.ad.save(update_fields=["placement"])
        self.ad.mark_paid()
        self.ad.approve(by=self.admin)
        self.assertEqual(self.client.get("/api/v1/ads/live/?placement=home").data, [])
        self.assertEqual(len(self.client.get("/api/v1/ads/live/?placement=events").data), 1)

    def test_approval_runs_for_the_days_paid_for(self):
        self.ad.mark_paid()
        self.ad.approve(by=self.admin)
        self.assertEqual((self.ad.ends_at - self.ad.starts_at).days, 7)

    def test_rejected_advert_never_shows(self):
        self.ad.mark_paid()
        self.ad.reject(by=self.admin, reason="Wrong image")
        self.assertEqual(self.client.get("/api/v1/ads/live/?placement=home").data, [])


class AdPagesTest(TestCase):
    def test_advertise_page_loads(self):
        self.assertEqual(self.client.get("/advertise/").status_code, 200)

    def test_callback_page_loads(self):
        self.assertEqual(self.client.get("/advertise/callback/").status_code, 200)
