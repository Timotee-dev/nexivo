"""Complimentary tickets: super-admin only, real tickets, emailed, audited."""
from decimal import Decimal
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase

from accounts.models import AuditLog, User
from bookings.complimentary import issue_complimentary_tickets, parse_recipients
from bookings.models import Booking
from tests.test_bookings_payments import make_setup


class ComplimentaryTest(TestCase):
    def setUp(self):
        self.host, self.cust, self.event, self.tt = make_setup()
        self.tt.price = Decimal("2500")
        self.tt.is_free = False
        self.tt.is_active = False          # closed to the public, like "First wave"
        self.tt.quantity_total = self.tt.quantity_remaining = 40
        self.tt.save()
        self.admin = User.objects.create_superuser(
            email="boss@t.test", password="pass", username="boss")

    def _issue(self, text, who=None):
        with patch("notifications.channels.email_channel.send_email",
                   return_value=(True, None)) as send, \
             self.captureOnCommitCallbacks(execute=True):
            out = issue_complimentary_tickets(
                issued_by=who or self.admin, ticket_type=self.tt,
                recipients=parse_recipients(text))
        return out, send

    def test_each_person_gets_a_real_free_ticket_by_email(self):
        bookings, send = self._issue("Ada Obi, ada@t.test\nTolu Bello, tolu@t.test, 2")
        self.assertEqual(len(bookings), 2)
        self.assertEqual(send.call_count, 2)
        for b in bookings:
            b.refresh_from_db()
            self.assertEqual(b.status, Booking.Status.CONFIRMED)
            self.assertEqual(b.total_amount, 0)
            self.assertIn("Complimentary", b.notes)
            self.assertIsNotNone(b.confirmation_email_sent_at)
        from tickets.models import Ticket
        self.assertEqual(Ticket.objects.filter(booking_item__booking=bookings[1]).count(), 2)
        self.tt.refresh_from_db()
        self.assertEqual(self.tt.quantity_remaining, 37)

    def test_written_to_audit_log_with_who_issued(self):
        self._issue("Ada Obi, ada@t.test")
        log = AuditLog.objects.get(action=AuditLog.Action.COMPLIMENTARY_ISSUED)
        self.assertEqual(log.actor, self.admin)
        self.assertEqual(log.metadata["tickets"], 1)

    def test_a_host_cannot_issue_them(self):
        with self.assertRaises(ValidationError):
            self._issue("Ada Obi, ada@t.test", who=self.host)
        self.assertFalse(Booking.objects.exists())

    def test_all_or_nothing_when_not_enough_left(self):
        text = "\n".join(f"P{i} X, p{i}@t.test" for i in range(41))
        with self.assertRaises(ValidationError):
            self._issue(text)
        self.assertFalse(Booking.objects.exists())

    def test_bad_lines_are_reported_and_nothing_issued(self):
        with self.assertRaises(ValidationError) as cm:
            parse_recipients("Ada Obi, ada@t.test\nno email here\nBola, bola@gmail")
        self.assertEqual(len(cm.exception.messages), 2)

    def test_admin_page_is_super_admin_only(self):
        url = f"/admin/events/event/{self.event.pk}/complimentary/"
        staff = User.objects.create_user(email="staff@t.test", password="pass",
                                         username="staff", is_staff=True)
        self.client.force_login(staff)
        self.assertIn(self.client.get(url).status_code, (302, 403))
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_admin_page_issues_tickets(self):
        self.client.force_login(self.admin)
        with patch("notifications.channels.email_channel.send_email", return_value=(True, None)):
            resp = self.client.post(
                f"/admin/events/event/{self.event.pk}/complimentary/",
                {"ticket_type": str(self.tt.pk), "recipients": "Ada Obi, ada@t.test", "note": "test"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(Booking.objects.filter(customer_email="ada@t.test").count(), 1)
