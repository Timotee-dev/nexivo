"""Nexivo's own AI assistant and the autopilot jobs."""
import datetime
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import HostProfile, User
from autopilot import jobs
from autopilot.brain import understand
from autopilot.models import AutopilotLog, SupportConversation
from bookings.models import Booking
from bookings.services import confirm_booking, create_booking
from events.models import Event, TicketType
from payments.models import Payment
from tests.test_bookings_payments import make_setup
from tests.test_events import auth_client

SEND = "notifications.channels.email_channel.send_email"


def _emails_to(m, email):
    return [c.kwargs for c in m.call_args_list if c.kwargs.get("to_email") == email]


class UnderstandingTest(TestCase):
    CASES = {
        "abeg my ticket no drop for my email": "lost_ticket",
        "I bought ticket yesterday but I didnt get any email": "lost_ticket",
        "pls resend my tiket": "lost_ticket",
        "abeg my ticket no drop": "lost_ticket",
        "I don pay but dem no send ticket, money don comot my account": "payment_debited",
        "I paid with transfer and it says payment not completed": "payment_debited",
        "how much do you people charge": "fees",
        "my event is not showing on the website": "publish_event",
        "I created an event but nobody can see it": "publish_event",
        "when will i receive the money for my tickets": "payout_when",
        "my money never drop, i sold 5 tickets": "payout_missing",
        "how do I create event": "create_event",
        "how do i change my account number": "bank_setup",
        "can I refund my ticket": "refund",
        "i want to speak with a human": "human",
        "the gate guy said my ticket is invalid": "qr_scan",
        "how do my team scan tickets at the entrance": "scanner",
        "i forgot my password": "account",
        "can i give my ticket to my friend": "transfer_ticket",
    }

    def test_understands_common_questions_in_english_and_pidgin(self):
        wrong = {t: understand(t)["intent"] for t, want in self.CASES.items() if understand(t)["intent"] != want}
        self.assertEqual(wrong, {})

    def test_unrelated_message_is_not_guessed(self):
        self.assertEqual(understand("what's the weather today")["intent"], "")
        self.assertEqual(understand("asdkjh qwe zzz")["intent"], "")

    def test_pulls_out_email_and_reference(self):
        u = understand("my ticket NXV-43wykl0l never came, email is Kemi.A@Gmail.com")
        self.assertEqual((u["email"], u["ref"]), ("kemi.a@gmail.com", "NXV-43WYKL0L"))


class AssistantChatTest(TestCase):
    def setUp(self):
        self.host, self.cust, self.event, self.tt = make_setup()
        self.api = APIClient()

    def ask(self, client=None, **data):
        return (client or self.api).post("/api/v1/assistant/ask/", data, format="json").json()

    def _paid_booking(self, email="buyer@t.test"):
        b = create_booking(customer=self.cust, event_id=self.event.id,
                           items=[{"ticket_type_id": self.tt.id, "quantity": 1}])
        Booking.objects.filter(pk=b.pk).update(customer_email=email)
        b.refresh_from_db()
        with patch(SEND, return_value=(True, None)):
            confirm_booking(b)
        return b

    def test_asks_for_email_then_resends(self):
        self._paid_booking("buyer@t.test")
        r = self.ask(message="I didn't receive my ticket")
        self.assertEqual(r["awaiting"], "lost_ticket")
        self.assertIn("email", r["text"].lower())
        with patch("notifications.tasks.queue_booking_confirmation") as q:
            r = self.ask(message="buyer@t.test", awaiting="lost_ticket", earlier="I didn't receive my ticket")
        self.assertEqual(q.call_count, 1)
        self.assertTrue(q.call_args.kwargs["force_resend"])
        self.assertIn("resent", r["text"])
        conv = SupportConversation.objects.get()
        self.assertEqual((conv.intent, conv.email, conv.escalated), ("lost_ticket", "buyer@t.test", False))

    def test_reply_does_not_reveal_whether_a_stranger_bought_tickets(self):
        self._paid_booking("buyer@t.test")
        with patch("notifications.tasks.queue_booking_confirmation"):
            has = self.ask(message="resend my ticket to buyer@t.test")["text"]
            hasnt = self.ask(message="resend my ticket to nobody@t.test")["text"]
        self.assertEqual(has.replace("buyer@t.test", "X"), hasnt.replace("nobody@t.test", "X"))

    def test_resend_is_rate_limited(self):
        with patch("notifications.tasks.queue_booking_confirmation"), patch(SEND, return_value=(True, None)):
            for _ in range(3):
                self.ask(message="resend my ticket a@t.test")
            r = self.ask(message="resend my ticket a@t.test")
        self.assertIn("already resent", r["text"])
        self.assertTrue(r["escalated"])

    def test_recheck_confirms_a_payment_paystack_says_is_paid(self):
        b = create_booking(customer=self.cust, event_id=self.event.id, items=[{"ticket_type_id": self.tt.id, "quantity": 1}])
        p = Payment.objects.create(booking=b, customer=self.cust, gateway="paystack", gateway_reference="NXV-TEST0001",
                                   status=Payment.Status.PENDING, amount=Decimal("2130"),
                                   platform_commission_percent=5, platform_commission_amount=Decimal("100"),
                                   host_payout_amount=Decimal("1900"))

        def fake_verify(payment):
            Payment.objects.filter(pk=payment.pk).update(status=Payment.Status.SUCCESSFUL)
            payment.refresh_from_db()
            return payment
        with patch("payments.services.verify_and_finalize_payment", side_effect=fake_verify):
            r = self.ask(message=f"I paid but got no ticket, my email is {b.customer_email}")
        self.assertIn("Found it", r["text"])
        p.refresh_from_db()
        self.assertEqual(p.status, Payment.Status.SUCCESSFUL)

    def test_unpaid_recheck_goes_to_the_team(self):
        with patch(SEND, return_value=(True, None)) as m:
            r = self.ask(message="I was debited but no ticket. me@t.test")
        self.assertTrue(r["escalated"])
        self.assertEqual(len(_emails_to(m, "teetimo29@gmail.com")), 1)

    def test_signed_in_host_sees_their_drafts(self):
        Event.objects.create(host=self.host, title="Owambe Night", description="x", status=Event.Status.DRAFT,
                             event_type=Event.EventType.VIRTUAL, virtual_platform="Zoom",
                             start_datetime=timezone.now() + datetime.timedelta(days=9),
                             end_datetime=timezone.now() + datetime.timedelta(days=9, hours=3))
        r = self.ask(client=auth_client(self.host), message="my event is not showing")
        self.assertIn("Owambe Night", r["text"])
        self.assertIn("/manage/", r["text"])
        # someone else asking gets the general answer, not this host's events
        r2 = self.ask(client=auth_client(self.cust), message="my event is not showing")
        self.assertNotIn("Owambe Night", r2["text"])

    def test_host_payout_lookup_uses_their_own_subaccount(self):
        client = MagicMock()
        client.get_subaccount.return_value = {"active": True, "is_verified": True}
        client.list_settlements.return_value = [{"status": "success", "total_amount": 199155,
                                                 "settlement_date": "2026-12-24T11:16:00Z"}]
        with patch("payments.gateways.paystack.PaystackClient", return_value=client):
            r = self.ask(client=auth_client(self.host), message="I haven't received my payout")
        client.list_settlements.assert_called_once()
        self.assertEqual(client.list_settlements.call_args.kwargs["subaccount_code"], "ACCT_test")
        self.assertIn("1,991.55", r["text"])
        self.assertFalse(r["escalated"])

    def test_not_understood_is_handed_to_a_person(self):
        r = self.ask(message="qwerty zxcv blorp")
        self.assertEqual(r["awaiting"], "__fallback__")
        with patch(SEND, return_value=(True, None)) as m:
            r = self.ask(message="me@t.test", awaiting="__fallback__", earlier="qwerty zxcv blorp")
        self.assertTrue(r["escalated"])
        sent = _emails_to(m, "teetimo29@gmail.com")
        self.assertEqual(len(sent), 1)
        self.assertIn("qwerty", sent[0]["context"]["message"])

    def test_expired_token_still_gets_an_answer(self):
        c = APIClient()
        c.credentials(HTTP_AUTHORIZATION="Bearer not-a-real-token")
        r = c.post("/api/v1/assistant/ask/", {"message": "how much do you charge"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertIn("5%", r.json()["text"])

    def test_contact_form_emails_the_answer_back(self):
        with patch(SEND, return_value=(True, None)) as m:
            r = self.api.post("/api/v1/assistant/contact/", {"name": "Ada", "email": "ada@t.test",
                                                              "subject": "Fees", "message": "how much do you charge"},
                              format="json")
        self.assertEqual(r.status_code, 200)
        to_ada = _emails_to(m, "ada@t.test")
        self.assertEqual(len(to_ada), 1)
        self.assertIn("5%", to_ada[0]["context"]["answer"])

    def test_answers_render_in_email_templates(self):
        from django.template.loader import render_to_string
        html = render_to_string("emails/autopilot_support_reply.html",
                                {"name": "Ada", "question": "q", "answer": "line1\nline2 https://nexivo.com.ng",
                                 "escalated": True, "frontend_url": "x"})
        self.assertIn("line1<br>line2", html)


class HostFollowupTest(TestCase):
    def setUp(self):
        self.host, self.cust, self.event, self.tt = make_setup()

    def _new_host(self, email, joined_hours_ago):
        u = User.objects.create_user(email=email, password="x", username=email, role=User.Role.HOST)
        User.objects.filter(pk=u.pk).update(date_joined=timezone.now() - datetime.timedelta(hours=joined_hours_ago))
        return u

    def test_welcome_goes_once_to_hosts_without_events(self):
        new = self._new_host("new@t.test", 30)
        self._new_host("fresh@t.test", 2)          # too early
        with patch(SEND, return_value=(True, None)) as m:
            jobs.host_followups()
            jobs.host_followups()
        self.assertEqual(len(_emails_to(m, new.email)), 1)
        self.assertFalse(_emails_to(m, "fresh@t.test"))
        self.assertFalse(_emails_to(m, self.host.email))   # already has an event

    def test_drafts_get_day1_and_day3_nudges(self):
        e = Event.objects.create(host=self.host, title="Tt", description="x", status=Event.Status.DRAFT,
                                 event_type=Event.EventType.VIRTUAL, virtual_platform="Zoom",
                                 start_datetime=timezone.now() + datetime.timedelta(days=9),
                                 end_datetime=timezone.now() + datetime.timedelta(days=9, hours=3))
        with patch(SEND, return_value=(True, None)) as m:
            jobs.host_followups()                                   # brand new: nothing
            Event.objects.filter(pk=e.pk).update(created_at=timezone.now() - datetime.timedelta(hours=25))
            jobs.host_followups(); jobs.host_followups()
            Event.objects.filter(pk=e.pk).update(created_at=timezone.now() - datetime.timedelta(hours=73))
            jobs.host_followups(); jobs.host_followups()
        sent = _emails_to(m, self.host.email)
        self.assertEqual(len(sent), 2)
        self.assertFalse(sent[0]["context"]["second"])
        self.assertTrue(sent[1]["context"]["second"])


class DailyHealthTest(TestCase):
    def setUp(self):
        self.host, self.cust, self.event, self.tt = make_setup()

    def test_quiet_when_all_is_well(self):
        with patch(SEND, return_value=(True, None)) as m, \
             patch("autopilot.jobs._reconcile_with_paystack"):
            jobs.daily_health(force=True)
        self.assertFalse(m.called)

    def test_runs_once_a_day_after_8am(self):
        at = datetime.datetime(2027, 1, 5, 6, 0, tzinfo=jobs.LAGOS)
        with patch("autopilot.jobs.timezone.now", return_value=at), patch("autopilot.jobs._reconcile_with_paystack"):
            self.assertEqual(jobs.daily_health(), "not yet 8am")
        at = at.replace(hour=9)
        with patch("autopilot.jobs.timezone.now", return_value=at), patch("autopilot.jobs._reconcile_with_paystack"):
            self.assertNotIn("already", jobs.daily_health())
            self.assertEqual(jobs.daily_health(), "already ran today")

    def test_confirms_payment_paystack_has_and_reports_unknown_ones(self):
        b = create_booking(customer=self.cust, event_id=self.event.id, items=[{"ticket_type_id": self.tt.id, "quantity": 1}])
        p = Payment.objects.create(booking=b, customer=self.cust, gateway="paystack", gateway_reference="NXV-AAAA1111",
                                   status=Payment.Status.PENDING, amount=Decimal("2130"),
                                   platform_commission_percent=5, platform_commission_amount=Decimal("100"),
                                   host_payout_amount=Decimal("1900"))
        client = MagicMock()
        client.list_transactions.return_value = [{"reference": "NXV-AAAA1111"}, {"reference": "NXV-GHOST999"},
                                                 {"reference": "ADS-123"}]

        def fake_verify(payment):
            Payment.objects.filter(pk=payment.pk).update(status=Payment.Status.SUCCESSFUL)
            payment.refresh_from_db()
            return payment
        with self.settings(PAYSTACK_SECRET_KEY="sk_test_x"), \
             patch("payments.gateways.paystack.PaystackClient", return_value=client), \
             patch("payments.services.verify_and_finalize_payment", side_effect=fake_verify), \
             patch(SEND, return_value=(True, None)) as m:
            result = jobs.daily_health(force=True)
        p.refresh_from_db()
        self.assertEqual(p.status, Payment.Status.SUCCESSFUL)
        self.assertIn("confirmed NXV-AAAA1111", result)
        alert = _emails_to(m, "teetimo29@gmail.com")
        self.assertEqual(len(alert), 1)
        self.assertIn("NXV-GHOST999", alert[0]["context"]["issues"][0]["detail"])

    def test_flags_paid_event_whose_host_cannot_be_paid(self):
        TicketType.objects.filter(pk=self.tt.pk).update(price=Decimal("2000"), is_free=False)
        HostProfile.objects.filter(user=self.host).update(paystack_subaccount_code="")
        with patch(SEND, return_value=(True, None)) as m, patch("autopilot.jobs._reconcile_with_paystack"):
            jobs.daily_health(force=True)
        issues = _emails_to(m, "teetimo29@gmail.com")[0]["context"]["issues"]
        self.assertIn("no payout account", issues[0]["title"])


class PayoutWatchdogTest(TestCase):
    def setUp(self):
        self.host, self.cust, self.event, self.tt = make_setup()
        b = create_booking(customer=self.cust, event_id=self.event.id, items=[{"ticket_type_id": self.tt.id, "quantity": 1}])
        Payment.objects.create(booking=b, customer=self.cust, gateway="paystack", gateway_reference="NXV-PAID0001",
                               status=Payment.Status.SUCCESSFUL, amount=Decimal("2130"),
                               platform_commission_percent=5, platform_commission_amount=Decimal("106.50"),
                               host_payout_amount=Decimal("1991.55"),
                               paid_at=timezone.now() - datetime.timedelta(days=5))

    def run_with(self, sub, settlements):
        client = MagicMock()
        client.get_subaccount.return_value = sub
        client.list_settlements.return_value = settlements
        with self.settings(PAYSTACK_SECRET_KEY="sk_test_x"), \
             patch("payments.gateways.paystack.PaystackClient", return_value=client), \
             patch(SEND, return_value=(True, None)) as m:
            jobs.payout_watchdog()
            jobs.payout_watchdog()
        return m

    def test_quiet_when_paid(self):
        day = (timezone.now() - datetime.timedelta(days=4)).date().isoformat()
        m = self.run_with({"active": True, "is_verified": True},
                          [{"id": 1, "status": "success", "total_amount": 199155, "settlement_date": day}])
        self.assertFalse(m.called)

    def test_failed_payout_tells_host_and_nexora_once(self):
        day = (timezone.now() - datetime.timedelta(days=4)).date().isoformat()
        m = self.run_with({"active": True, "is_verified": True},
                          [{"id": 7, "status": "failed", "total_amount": 199155, "settlement_date": day}])
        self.assertEqual(len(_emails_to(m, self.host.email)), 1)
        admin = _emails_to(m, "teetimo29@gmail.com")
        self.assertTrue(any("Payout failed" in a["subject"] for a in admin))

    def test_unverified_subaccount_and_missing_payout_are_flagged(self):
        m = self.run_with({"active": True, "is_verified": False}, [])
        subjects = [a["subject"] for a in _emails_to(m, "teetimo29@gmail.com")]
        self.assertEqual(len(subjects), 2)
        self.assertTrue(any("not verified" in s for s in subjects))
        self.assertTrue(any("may be missing" in s for s in subjects))
        self.assertFalse(_emails_to(m, self.host.email))
        self.assertEqual(AutopilotLog.objects.filter(kind="payout_gap").count(), 1)
