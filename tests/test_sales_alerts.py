"""Host sees real sales; host is emailed on every sale; background jobs start."""
from decimal import Decimal
from unittest.mock import patch

from django.core import mail
from django.db import connection
from django.test import TestCase, TransactionTestCase

from bookings.models import Booking
from bookings.services import confirm_booking, create_booking
from events.models import TicketType
from tests.test_bookings_payments import make_setup
from tests.test_events import auth_client


class TierSoldCountTest(TestCase):
    def test_unpaid_checkouts_are_not_counted_as_sold(self):
        host, cust, event, tt = make_setup()
        TicketType.objects.filter(pk=tt.pk).update(price=Decimal("2000"), is_free=False)
        paid = create_booking(customer=cust, event_id=event.id, items=[{"ticket_type_id": tt.id, "quantity": 1}])
        confirm_booking(paid)
        create_booking(customer=cust, event_id=event.id, items=[{"ticket_type_id": tt.id, "quantity": 2}])  # unpaid
        d = auth_client(host).get(f"/api/v1/events/{event.slug}/").json()
        tier = next(t for t in d["ticket_types"] if t["id"] == str(tt.id))
        self.assertEqual((tier["sold_count"], tier["held_count"]), (1, 2))
        # buyers don't see the host's numbers
        d2 = self.client.get(f"/api/v1/events/{event.slug}/").json()
        self.assertNotIn("sold_count", d2["ticket_types"][0])


class HostSaleEmailTest(TestCase):
    def _sent_to(self, m, email):
        return [c.kwargs for c in m.call_args_list if c.kwargs.get("to_email") == email]

    def test_host_emailed_once_per_sale(self):
        host, cust, event, tt = make_setup()
        b = create_booking(customer=cust, event_id=event.id, items=[{"ticket_type_id": tt.id, "quantity": 2}])
        with patch("notifications.channels.email_channel.send_email", return_value=(True, None)) as m:
            with self.captureOnCommitCallbacks(execute=True):
                confirm_booking(b)
            to_host = self._sent_to(m, host.email)
            self.assertEqual(len(to_host), 1)
            self.assertIn("New ticket sale", to_host[0]["subject"])
            self.assertEqual(to_host[0]["context"]["items"], [f"2 × {tt.name}"])
            # running the alert again does nothing
            from notifications.tasks import notify_host_of_sale_task
            self.assertEqual(notify_host_of_sale_task(str(b.id)), "skipped")
            self.assertEqual(len(self._sent_to(m, host.email)), 1)
        from django.template.loader import render_to_string
        html = render_to_string("emails/host_new_sale.html", {**to_host[0]["context"], "frontend_url": "x"})
        self.assertIn("You just sold a ticket", html)

    def test_no_alert_for_complimentary(self):
        host, cust, event, tt = make_setup()
        b = create_booking(customer=cust, event_id=event.id, items=[{"ticket_type_id": tt.id, "quantity": 1}])
        Booking.objects.filter(pk=b.pk).update(is_complimentary=True)
        b.refresh_from_db()
        with patch("notifications.channels.email_channel.send_email", return_value=(True, None)) as m:
            with self.captureOnCommitCallbacks(execute=True):
                confirm_booking(b)
        self.assertFalse(self._sent_to(m, host.email))


class SchedulerBootTest(TransactionTestCase):
    def test_only_one_process_gets_the_scheduler(self):
        if connection.vendor != "postgresql":
            self.skipTest("advisory locks need Postgres")
        from core.scheduler_boot import try_become_scheduler
        first = try_become_scheduler()
        self.assertIsNotNone(first)
        self.assertIsNone(try_become_scheduler())     # second process waits
        first.close()
        again = try_become_scheduler()                # holder gone: someone takes over
        self.assertIsNotNone(again)
        again.close()


class AdminNewEventEmailTest(TestCase):
    def test_nexora_emailed_when_host_creates_event(self):
        from accounts.models import User
        host, cust, event, tt = make_setup()
        boss = User.objects.create_user(email="boss@t.test", password="p", username="boss",
                                        role=User.Role.SUPER_ADMIN)
        payload = {"title": "Ondo Rooftop Jam", "description": "Big night", "event_type": "virtual",
                   "virtual_platform": "Zoom",
                   "start_datetime": "2027-02-01T18:00:00Z", "end_datetime": "2027-02-01T23:00:00Z",
                   "ticket_types": [{"name": "Free", "price": "0", "quantity_total": 50}]}
        with patch("notifications.channels.email_channel.send_email", return_value=(True, None)) as m:
            with self.captureOnCommitCallbacks(execute=True):
                r = auth_client(host).post("/api/v1/events/mine/", payload, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        sent = [c.kwargs for c in m.call_args_list if c.kwargs.get("to_email") == "boss@t.test"]
        self.assertEqual(len(sent), 1)
        self.assertIn("Ondo Rooftop Jam", sent[0]["subject"])
        from django.template.loader import render_to_string
        self.assertIn("New event just created", render_to_string("emails/admin_new_event.html", sent[0]["context"]))
