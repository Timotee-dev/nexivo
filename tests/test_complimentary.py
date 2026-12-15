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
        self.assertEqual(self.tt.quantity_remaining, 40)  # stock untouched
        self.assertTrue(all(b.is_complimentary for b in bookings))

    def test_written_to_audit_log_with_who_issued(self):
        self._issue("Ada Obi, ada@t.test")
        log = AuditLog.objects.get(action=AuditLog.Action.COMPLIMENTARY_ISSUED)
        self.assertEqual(log.actor, self.admin)
        self.assertEqual(log.metadata["tickets"], 1)

    def test_a_host_cannot_issue_them(self):
        with self.assertRaises(ValidationError):
            self._issue("Ada Obi, ada@t.test", who=self.host)
        self.assertFalse(Booking.objects.exists())

    def test_more_than_100_in_one_run_is_refused(self):
        text = "\n".join(f"P{i} X, p{i}@t.test" for i in range(101))
        with self.assertRaises(ValidationError):
            parse_recipients(text)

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


class HiddenFromHostTest(TestCase):
    """The host must not see complimentary tickets anywhere on their side."""
    def setUp(self):
        from bookings.services import create_booking, confirm_booking
        self.host, self.cust, self.event, self.tt = make_setup()
        self.admin = User.objects.create_superuser(email="boss@t.test", password="pass", username="boss")
        # one normal paid-style booking
        b = create_booking(customer=self.cust, event_id=self.event.id,
                           items=[{"ticket_type_id": self.tt.id, "quantity": 1}])
        with patch("notifications.channels.email_channel.send_email", return_value=(True, None)):
            confirm_booking(b)
            issue_complimentary_tickets(issued_by=self.admin, ticket_type=self.tt,
                                        recipients=parse_recipients("Ada Obi, ada@t.test, 3"))

    def test_host_counts_and_lists_ignore_complimentary(self):
        from analytics.services import host_dashboard, event_analytics, export_bookings_csv
        self.event.refresh_from_db()
        self.assertEqual(self.event.tickets_sold_count, 1)
        self.assertEqual(host_dashboard(self.host)["total_tickets_sold"], 1)
        self.assertEqual(event_analytics(self.event)["tickets_sold"], 1)
        csv = export_bookings_csv(self.event)
        csv = csv.getvalue() if hasattr(csv, "getvalue") else (csv.content.decode() if hasattr(csv, "content") else str(csv))
        self.assertNotIn("ada@t.test", csv)

    def test_host_bookings_api_hides_them_admin_sees_them(self):
        from tests.test_events import auth_client
        url = f"/api/v1/bookings/event/{self.event.id}/"
        r = auth_client(self.host).get(url)
        self.assertEqual(r.status_code, 200)
        body = r.content.decode()
        self.assertNotIn("ada@t.test", body)
        self.assertIn("ada@t.test", auth_client(self.admin).get(url).content.decode())


class BackfillOldComplimentaryTest(TestCase):
    """Tickets issued before the flag existed get hidden by migration 0007."""
    def test_existing_ones_are_flagged_uncounted_and_restocked(self):
        import importlib
        from django.apps import apps
        from django.db.models import F
        from events.models import Event, TicketType
        host, cust, event, tt = make_setup()
        admin = User.objects.create_superuser(email="boss@t.test", password="pass", username="boss")
        with patch("notifications.channels.email_channel.send_email", return_value=(True, None)):
            b = issue_complimentary_tickets(issued_by=admin, ticket_type=tt,
                                            recipients=parse_recipients("Ada Obi, ada@t.test, 2"))[0]
        # make it look like the old version did: unflagged, counted, stock taken
        Booking.objects.filter(pk=b.pk).update(is_complimentary=False)
        Event.objects.filter(pk=event.pk).update(tickets_sold_count=F("tickets_sold_count") + 2)
        TicketType.objects.filter(pk=tt.pk).update(quantity_remaining=F("quantity_remaining") - 2)

        mig = importlib.import_module("bookings.migrations.0007_mark_existing_complimentary")
        mig.forwards(apps, None)
        mig.forwards(apps, None)  # running twice changes nothing more

        b.refresh_from_db(); event.refresh_from_db(); tt.refresh_from_db()
        self.assertTrue(b.is_complimentary)
        self.assertEqual(event.tickets_sold_count, 0)
        self.assertEqual(tt.quantity_remaining, 10)


class ComplimentaryLooksNormalTest(TestCase):
    """Holder sees the tier price as 'Ticket Price', never ₦0 and never 'Total Paid'."""
    def setUp(self):
        self.host, self.cust, self.event, self.tt = make_setup()
        self.tt.price = Decimal("2500"); self.tt.is_free = False; self.tt.save()
        self.admin = User.objects.create_superuser(email="boss@t.test", password="pass", username="boss")

    def test_email_shows_ticket_price_not_zero(self):
        with patch("notifications.channels.email_channel.send_email", return_value=(True, None)) as send, \
             self.captureOnCommitCallbacks(execute=True):
            b = issue_complimentary_tickets(issued_by=self.admin, ticket_type=self.tt,
                                            recipients=parse_recipients("Ada Obi, ada@t.test, 2"))[0]
        html = send.call_args.kwargs["html_body"]
        self.assertIn("Ticket Price", html)
        self.assertIn("5,000.00", html)
        self.assertNotIn("Total Paid", html)
        self.assertNotIn("₦0.00", html)
        b.refresh_from_db()
        self.assertEqual(b.total_amount, 0)          # the record stays honest
        self.assertEqual(b.display_total, Decimal("5000"))

    def test_paid_bookings_still_say_total_paid(self):
        from notifications.services import notify_booking_confirmed
        from bookings.services import create_booking
        b = create_booking(customer=self.cust, event_id=self.event.id,
                           items=[{"ticket_type_id": self.tt.id, "quantity": 1}])
        b.status = Booking.Status.CONFIRMED; b.save(update_fields=["status"])
        with patch("notifications.channels.email_channel.send_email", return_value=(True, None)) as send:
            notify_booking_confirmed(b)
        self.assertIn("Total Paid", send.call_args.kwargs["html_body"])
