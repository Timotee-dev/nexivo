"""
The two emails that grow the platform: the selling guide when an event goes
live, and the results summary when it is over. Both must fire once and only
once, and neither may block or break publishing.
"""
import datetime
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from events.models import Event
from notifications.tasks import (
    send_host_event_results_task,
    send_host_publish_guide_task,
)
from tests.test_events import auth_client, make_event, make_verified_host


class PublishGuideTest(TestCase):
    def setUp(self):
        self.host = make_verified_host()
        self.event = make_event(self.host, status=Event.Status.DRAFT)

    def test_publishing_queues_the_guide(self):
        with patch("notifications.tasks.send_host_publish_guide_task.delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                resp = auth_client(self.host).post(f"/api/v1/events/{self.event.slug}/publish/")
        self.assertEqual(resp.status_code, 200)
        delay.assert_called_once_with(str(self.event.id))

    def test_guide_sends_once(self):
        with patch("notifications.services.notify_host_event_published") as send:
            self.assertEqual(send_host_publish_guide_task(str(self.event.id)), "sent")
            self.assertEqual(send_host_publish_guide_task(str(self.event.id)), "already_sent")
        self.assertEqual(send.call_count, 1)

    def test_a_failed_guide_can_be_retried(self):
        with patch("notifications.services.notify_host_event_published",
                   side_effect=RuntimeError("mail down")):
            with patch.object(send_host_publish_guide_task, "retry",
                              side_effect=RuntimeError("retry")):
                with self.assertRaises(RuntimeError):
                    send_host_publish_guide_task(str(self.event.id))
        self.event.refresh_from_db()
        self.assertIsNone(self.event.host_guide_sent_at)

    def test_publishing_still_works_if_the_queue_is_broken(self):
        """A broken mail queue must never stop a host publishing."""
        with patch("notifications.tasks.send_host_publish_guide_task.delay",
                   side_effect=RuntimeError("broker down")):
            with self.captureOnCommitCallbacks(execute=True):
                resp = auth_client(self.host).post(f"/api/v1/events/{self.event.slug}/publish/")
        self.assertEqual(resp.status_code, 200)
        self.event.refresh_from_db()
        self.assertEqual(self.event.status, Event.Status.PUBLISHED)


class EventResultsTest(TestCase):
    def setUp(self):
        self.host = make_verified_host()
        self.event = make_event(self.host, status=Event.Status.PUBLISHED)
        # Finished yesterday, so it is due a summary.
        self.event.start_datetime = timezone.now() - datetime.timedelta(days=1, hours=4)
        self.event.end_datetime = timezone.now() - datetime.timedelta(days=1)
        self.event.view_count = 200
        self.event.save(update_fields=["start_datetime", "end_datetime", "view_count"])

    def test_finished_event_gets_a_summary(self):
        with patch("notifications.services.notify_host_event_results") as send:
            self.assertEqual(send_host_event_results_task(), 1)
        send.assert_called_once()
        self.event.refresh_from_db()
        self.assertIsNotNone(self.event.results_email_sent_at)

    def test_summary_is_not_sent_twice(self):
        with patch("notifications.services.notify_host_event_results") as send:
            send_host_event_results_task()
            send_host_event_results_task()
        self.assertEqual(send.call_count, 1)

    def test_event_that_has_not_finished_gets_nothing(self):
        self.event.end_datetime = timezone.now() + datetime.timedelta(days=3)
        self.event.save(update_fields=["end_datetime"])
        with patch("notifications.services.notify_host_event_results") as send:
            send_host_event_results_task()
        send.assert_not_called()

    def test_event_that_just_ended_waits_for_late_check_ins(self):
        """Six-hour grace, so door sales and scans are counted."""
        self.event.end_datetime = timezone.now() - datetime.timedelta(hours=1)
        self.event.save(update_fields=["end_datetime"])
        with patch("notifications.services.notify_host_event_results") as send:
            send_host_event_results_task()
        send.assert_not_called()

    def test_old_events_are_not_mailed_when_this_is_switched_on(self):
        self.event.end_datetime = timezone.now() - datetime.timedelta(days=40)
        self.event.save(update_fields=["end_datetime"])
        with patch("notifications.services.notify_host_event_results") as send:
            send_host_event_results_task()
        send.assert_not_called()

    def test_a_failed_summary_is_retried_next_run(self):
        with patch("notifications.services.notify_host_event_results",
                   side_effect=RuntimeError("mail down")):
            send_host_event_results_task()
        self.event.refresh_from_db()
        self.assertIsNone(self.event.results_email_sent_at)
