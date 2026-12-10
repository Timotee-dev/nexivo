"""
On 26 Nov deleting an event cascaded to every booking, ticket and payment on
it, and a live event's paid buyers vanished. Paid records must never be
deletable by deleting the thing they hang off.
"""
from django.db.models import ProtectedError
from django.test import TestCase

from bookings.models import Booking
from tests.test_bookings_payments import create_booking, make_setup
from tests.test_events import auth_client


class PaidRecordsProtectedTest(TestCase):
    def setUp(self):
        self.host, self.cust, self.event, self.tt = make_setup()
        self.booking = create_booking(
            customer=self.cust, event_id=self.event.id,
            items=[{"ticket_type_id": self.tt.id, "quantity": 1}],
        )

    def _confirm(self):
        self.booking.status = Booking.Status.CONFIRMED
        self.booking.save(update_fields=["status"])

    def test_host_cannot_delete_an_event_with_paid_buyers(self):
        self._confirm()
        resp = auth_client(self.host).delete(f"/api/v1/events/{self.event.slug}/")
        self.assertEqual(resp.status_code, 409)
        self.assertIn("sold tickets", resp.data["detail"])
        self.assertTrue(Booking.objects.filter(pk=self.booking.pk).exists())

    def test_event_with_only_abandoned_checkouts_still_deletes(self):
        resp = auth_client(self.host).delete(f"/api/v1/events/{self.event.slug}/")
        self.assertEqual(resp.status_code, 204)
        self.assertFalse(Booking.objects.filter(pk=self.booking.pk).exists())

    def test_database_refuses_to_cascade_an_event_into_its_bookings(self):
        """Even from the admin or a shell, the event can't take bookings with it."""
        with self.assertRaises(ProtectedError):
            self.event.delete()

    def test_closing_a_buyers_account_keeps_their_paid_ticket(self):
        self._confirm()
        resp = auth_client(self.cust).delete("/api/v1/auth/account/")
        self.assertEqual(resp.status_code, 200)
        self.cust.refresh_from_db()
        self.assertFalse(self.cust.is_active)
        self.assertTrue(Booking.objects.filter(pk=self.booking.pk).exists())

    def test_host_account_deletion_does_not_wipe_buyers(self):
        self._confirm()
        auth_client(self.host).delete("/api/v1/auth/account/")
        self.assertTrue(Booking.objects.filter(pk=self.booking.pk).exists())
