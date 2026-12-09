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

        with patch("notifications.tasks.send_booking_confirmation_task.delay") as delay:
            with patch("notifications.services.notify_booking_confirmed") as inline:
                confirm_booking(booking)

        # Queued, and not sent inside the request.
        delay.assert_called_once()
        inline.assert_not_called()
        self.assertEqual(delay.call_args[0][0], str(booking.id))
