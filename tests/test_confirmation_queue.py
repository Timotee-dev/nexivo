"""
The confirmation email now runs in a Celery task instead of inside the web
request. These guard the two things that could go wrong with that move:
the customer getting two ticket emails, and the customer getting none.
"""
from unittest.mock import patch

from django.test import TestCase, TransactionTestCase

from bookings.models import Booking
from notifications.tasks import send_booking_confirmation_task
from tests.test_bookings_payments import create_booking, make_setup


class ConfirmationTaskTest(TestCase):
    def setUp(self):
        self.host, self.cust, self.event, self.tt = make_setup()
        self.booking = create_booking(
            customer=self.cust,
            event_id=self.event.id,
            items=[{"ticket_type_id": self.tt.id, "quantity": 1}],
        )
        self.booking.status = Booking.Status.CONFIRMED
        self.booking.save(update_fields=["status"])

    def test_sends_once(self):
        with patch("notifications.services.notify_booking_confirmed") as send:
            result = send_booking_confirmation_task(str(self.booking.id))
        self.assertEqual(result, "sent")
        self.assertEqual(send.call_count, 1)
        self.booking.refresh_from_db()
        self.assertIsNotNone(self.booking.confirmation_email_sent_at)

    def test_running_the_task_twice_sends_one_email(self):
        """A Celery retry, or the same task delivered twice, must not
        send the customer a second ticket."""
        with patch("notifications.services.notify_booking_confirmed") as send:
            send_booking_confirmation_task(str(self.booking.id))
            second = send_booking_confirmation_task(str(self.booking.id))
        self.assertEqual(second, "already_sent")
        self.assertEqual(send.call_count, 1)

    def test_force_resend_overrides_the_guard(self):
        with patch("notifications.services.notify_booking_confirmed") as send:
            send_booking_confirmation_task(str(self.booking.id))
            send_booking_confirmation_task(str(self.booking.id), force_resend=True)
        self.assertEqual(send.call_count, 2)

    def test_unconfirmed_booking_gets_no_ticket_email(self):
        self.booking.status = Booking.Status.PENDING
        self.booking.save(update_fields=["status"])
        with patch("notifications.services.notify_booking_confirmed") as send:
            result = send_booking_confirmation_task(str(self.booking.id))
        self.assertEqual(result, "not_confirmed")
        send.assert_not_called()

    def test_a_failed_send_is_retried_not_silently_lost(self):
        """If the mail provider fails, the claim is released so the retry
        actually sends rather than seeing 'already sent'."""
        with patch("notifications.services.notify_booking_confirmed",
                   side_effect=RuntimeError("Brevo down")):
            with patch.object(send_booking_confirmation_task, "retry",
                              side_effect=RuntimeError("retry called")) as retry:
                with self.assertRaises(RuntimeError):
                    send_booking_confirmation_task(str(self.booking.id))
                retry.assert_called_once()
        self.booking.refresh_from_db()
        self.assertIsNone(self.booking.confirmation_email_sent_at)

    def test_missing_booking_does_not_crash_the_worker(self):
        import uuid
        self.assertEqual(send_booking_confirmation_task(str(uuid.uuid4())), "missing")


class ConfirmationIsQueuedAfterCommitTest(TransactionTestCase):
    """
    The task must be queued only once the transaction has committed —
    otherwise the worker can look the booking up before it exists and the
    customer never gets a ticket.
    """
    reset_sequences = True

    def test_confirm_booking_queues_instead_of_sending_inline(self):
        from bookings.services import confirm_booking

        host, cust, event, tt = make_setup()
        booking = create_booking(
            customer=cust, event_id=event.id,
            items=[{"ticket_type_id": tt.id, "quantity": 1}],
        )

        # With Redis configured, the job is queued after commit and not sent
        # inside the request.
        with self.settings(CELERY_ENABLED=True), \
             patch("notifications.tasks.send_booking_confirmation_task.apply_async") as queue, \
             patch("notifications.tasks.threading.Thread"), \
             patch("notifications.services.notify_booking_confirmed") as inline:
            confirm_booking(booking)

        queue.assert_called_once()
        inline.assert_not_called()
        self.assertEqual(queue.call_args.kwargs["args"][0], str(booking.id))


class WorkerDownWatchdogTest(TestCase):
    """
    Redis accepts the job but no worker runs it (stopped, crashed, never
    redeployed). Before this, the buyer paid and got nothing. The watchdog
    must send it — and must not send a second one if the worker did.
    """
    def setUp(self):
        self.host, self.cust, self.event, self.tt = make_setup()
        self.booking = create_booking(
            customer=self.cust, event_id=self.event.id,
            items=[{"ticket_type_id": self.tt.id, "quantity": 1}],
        )
        self.booking.status = Booking.Status.CONFIRMED
        self.booking.save(update_fields=["status"])

    def _watch(self, force=False, before=""):
        from notifications import tasks
        with patch.object(tasks, "close_old_connections"):
            tasks._watchdog(str(self.booking.id), force, before, 0)

    def test_sends_when_the_worker_never_picked_it_up(self):
        with patch("notifications.services.notify_booking_confirmed") as send:
            self._watch()
        send.assert_called_once()
        self.booking.refresh_from_db()
        self.assertIsNotNone(self.booking.confirmation_email_sent_at)

    def test_does_nothing_when_the_worker_already_sent_it(self):
        with patch("notifications.services.notify_booking_confirmed") as send:
            send_booking_confirmation_task(str(self.booking.id))
            self._watch()
        self.assertEqual(send.call_count, 1)

    def test_resend_is_not_doubled_when_the_worker_already_did_it(self):
        with patch("notifications.services.notify_booking_confirmed") as send:
            send_booking_confirmation_task(str(self.booking.id))
            self.booking.refresh_from_db()
            before = self.booking.confirmation_email_sent_at.isoformat()
            # worker handles the resend...
            send_booking_confirmation_task(str(self.booking.id), force_resend=True)
            # ...so the watchdog, comparing against the old timestamp, skips.
            self._watch(force=True, before=before)
        self.assertEqual(send.call_count, 2)

    def test_resend_goes_out_when_the_worker_is_down(self):
        with patch("notifications.services.notify_booking_confirmed") as send:
            send_booking_confirmation_task(str(self.booking.id))
            self.booking.refresh_from_db()
            before = self.booking.confirmation_email_sent_at.isoformat()
            self._watch(force=True, before=before)
        self.assertEqual(send.call_count, 2)

    def test_watchdog_starts_after_a_successful_queue(self):
        from notifications import tasks
        with self.settings(TICKET_EMAIL_WATCHDOG_SECONDS=90, CELERY_ENABLED=True), \
             patch.object(tasks.send_booking_confirmation_task, "apply_async"), \
             patch.object(tasks.threading, "Thread") as thread, \
             self.captureOnCommitCallbacks(execute=True):
            tasks.queue_booking_confirmation(self.booking)
        thread.assert_called_once()
        thread.return_value.start.assert_called_once()


class SendMissingTicketsCommandTest(TestCase):
    """Runs on every deploy so tickets stuck while the worker was down go out."""
    def setUp(self):
        from django.utils import timezone
        self.host, self.cust, self.event, self.tt = make_setup()
        self.booking = create_booking(
            customer=self.cust, event_id=self.event.id,
            items=[{"ticket_type_id": self.tt.id, "quantity": 1}],
        )
        self.booking.status = Booking.Status.CONFIRMED
        self.booking.confirmed_at = timezone.now()
        self.booking.save(update_fields=["status", "confirmed_at"])

    def test_sends_stuck_tickets_once(self):
        from django.core.management import call_command
        from io import StringIO
        with patch("notifications.services.notify_booking_confirmed") as send:
            call_command("send_missing_tickets", stdout=StringIO())
            call_command("send_missing_tickets", stdout=StringIO())
        send.assert_called_once()

    def test_dry_run_sends_nothing(self):
        from django.core.management import call_command
        from io import StringIO
        out = StringIO()
        with patch("notifications.services.notify_booking_confirmed") as send:
            call_command("send_missing_tickets", "--dry-run", stdout=out)
        send.assert_not_called()
        self.assertIn(self.booking.booking_reference, out.getvalue())


class NoRedisTest(TestCase):
    """Production has no Redis. Nothing may wait on a broker that isn't there."""
    def setUp(self):
        self.host, self.cust, self.event, self.tt = make_setup()
        self.booking = create_booking(
            customer=self.cust, event_id=self.event.id,
            items=[{"ticket_type_id": self.tt.id, "quantity": 1}],
        )
        self.booking.status = Booking.Status.CONFIRMED
        self.booking.save(update_fields=["status"])

    def test_without_redis_the_ticket_is_sent_here_and_celery_is_never_touched(self):
        from notifications import tasks
        with self.settings(CELERY_ENABLED=False), \
             patch.object(tasks.send_booking_confirmation_task, "apply_async") as queue, \
             patch.object(tasks.send_booking_confirmation_task, "delay") as delay, \
             patch("notifications.services.notify_booking_confirmed") as send, \
             self.captureOnCommitCallbacks(execute=True):
            tasks.queue_booking_confirmation(self.booking)
        queue.assert_not_called()
        delay.assert_not_called()
        send.assert_called_once()

    def test_broker_failure_still_sends(self):
        from notifications import tasks
        with self.settings(CELERY_ENABLED=True), \
             patch.object(tasks.send_booking_confirmation_task, "apply_async",
                          side_effect=ConnectionError("no broker")), \
             patch("notifications.services.notify_booking_confirmed") as send, \
             self.captureOnCommitCallbacks(execute=True):
            tasks.queue_booking_confirmation(self.booking)
        send.assert_called_once()

    def test_without_inline_mode_it_runs_in_a_thread_not_the_request(self):
        from notifications import background
        with self.settings(CELERY_ENABLED=False, BACKGROUND_TASKS_INLINE=False), \
             patch.object(background.threading, "Thread") as thread:
            how = background.run_in_background(lambda: None)
        self.assertEqual(how, "thread")
        thread.return_value.start.assert_called_once()


class SchedulerTest(TestCase):
    def test_every_job_runs_and_one_failure_does_not_stop_the_rest(self):
        from django.core.management import call_command
        from notifications.management.commands import run_scheduler as rs
        ran = []
        jobs = [("a", 1, lambda first: ran.append("a")),
                ("b", 1, lambda first: 1 / 0),
                ("c", 1, lambda first: ran.append("c"))]
        with patch.object(rs, "JOBS", jobs):
            call_command("run_scheduler", "--once")
        self.assertEqual(ran, ["a", "c"])

    def test_real_jobs_run_cleanly_on_an_empty_database(self):
        from django.core.management import call_command
        # the organiser finder must not search the real web from tests
        with patch("scout.jobs.start_search", return_value=True):
            call_command("run_scheduler", "--once")


class RejectedEmailIsNotMarkedSentTest(TestCase):
    """A ticket email Brevo rejects, or a send that dies half-way, must leave
    the booking unsent so the sweep retries it — never marked 'sent'."""
    def setUp(self):
        self.host, self.cust, self.event, self.tt = make_setup()
        self.booking = create_booking(
            customer=self.cust, event_id=self.event.id,
            items=[{"ticket_type_id": self.tt.id, "quantity": 1}],
        )
        self.booking.status = Booking.Status.CONFIRMED
        self.booking.save(update_fields=["status"])

    def test_brevo_rejection_leaves_it_unsent(self):
        with patch("notifications.channels.email_channel.send_email",
                   return_value=(False, "daily limit reached")), \
             patch.object(send_booking_confirmation_task, "retry",
                          side_effect=RuntimeError("retry")):
            with self.assertRaises(RuntimeError):
                send_booking_confirmation_task(str(self.booking.id))
        self.booking.refresh_from_db()
        self.assertIsNone(self.booking.confirmation_email_sent_at)

    def test_accepted_email_is_marked_sent(self):
        with patch("notifications.channels.email_channel.send_email",
                   return_value=(True, None)) as send:
            self.assertEqual(send_booking_confirmation_task(str(self.booking.id)), "sent")
        send.assert_called_once()
        self.booking.refresh_from_db()
        self.assertIsNotNone(self.booking.confirmation_email_sent_at)

    def test_ticket_goes_out_even_if_buyer_turned_notifications_off(self):
        from notifications.services import _get_preference
        pref = _get_preference(self.cust)
        pref.email_enabled = False
        pref.save()
        with patch("notifications.channels.email_channel.send_email",
                   return_value=(True, None)) as send:
            send_booking_confirmation_task(str(self.booking.id))
        send.assert_called_once()


class ResendUnverifiedTicketsTest(TestCase):
    """Marked sent in Nexivo but Brevo never got it -> resend. Brevo has it -> leave alone."""
    def setUp(self):
        import datetime
        from django.utils import timezone
        self.host, self.cust, self.event, self.tt = make_setup()
        self.event.end_datetime = timezone.now() + datetime.timedelta(days=5)
        self.event.save(update_fields=["end_datetime"])
        self.booking = create_booking(
            customer=self.cust, event_id=self.event.id,
            items=[{"ticket_type_id": self.tt.id, "quantity": 1}],
        )
        self.booking.status = Booking.Status.CONFIRMED
        self.booking.confirmed_at = timezone.now()
        self.booking.confirmation_email_sent_at = timezone.now()
        self.booking.save(update_fields=["status", "confirmed_at", "confirmation_email_sent_at"])

    def _run(self, brevo_events):
        from io import StringIO
        from django.core.management import call_command
        resp = type("R", (), {"status_code": 200, "json": lambda s: {"events": brevo_events}, "text": ""})()
        out = StringIO()
        with self.settings(BREVO_API_KEY="k"), \
             patch("notifications.management.commands.resend_unverified_tickets.requests.get",
                   return_value=resp), \
             patch("notifications.channels.email_channel.send_email",
                   return_value=(True, None)) as send:
            call_command("resend_unverified_tickets", stdout=out)
        return send, out.getvalue()

    def test_resends_when_brevo_never_received_it(self):
        send, out = self._run([])
        send.assert_called_once()
        self.assertIn("1 resent", out)

    def test_leaves_it_alone_when_brevo_has_it(self):
        send, out = self._run([{"event": "requests",
                                "subject": f"Booking confirmed — {self.event.title}"}])
        send.assert_not_called()
        self.assertIn("1 confirmed delivered", out)
