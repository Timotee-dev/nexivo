"""
The two emails that grow the platform: the selling guide when an event goes
live, and the results summary when it is over. Both must fire once and only
once, and neither may block or break publishing.
"""
import datetime
from unittest.mock import patch

from django.conf import settings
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
        # The task only sends 08:00-21:00 Lagos time. Pin the hour so these
        # tests don't fail just because they were run at night.
        noon = patch("notifications.tasks.timezone.localtime",
                     return_value=datetime.datetime(2026, 1, 1, 12, 0))
        noon.start()
        self.addCleanup(noon.stop)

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
        """Three-hour grace, so door sales and scans are counted."""
        self.event.end_datetime = timezone.now() - datetime.timedelta(hours=1)
        self.event.save(update_fields=["end_datetime"])
        with patch("notifications.services.notify_host_event_results") as send:
            send_host_event_results_task()
        send.assert_not_called()

    def test_nothing_is_sent_in_the_middle_of_the_night(self):
        """A party ending at 2am must not mail the host at 3am."""
        three_am = timezone.localtime(timezone.now()).replace(hour=3, minute=0)
        with patch("django.utils.timezone.localtime", return_value=three_am):
            with patch("notifications.services.notify_host_event_results") as send:
                self.assertEqual(send_host_event_results_task(), 0)
        send.assert_not_called()
        self.event.refresh_from_db()
        self.assertIsNone(self.event.results_email_sent_at)

    def test_it_sends_during_the_day(self):
        two_pm = timezone.localtime(timezone.now()).replace(hour=14, minute=0)
        with patch("django.utils.timezone.localtime", return_value=two_pm):
            with patch("notifications.services.notify_host_event_results") as send:
                self.assertEqual(send_host_event_results_task(), 1)
        send.assert_called_once()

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


class ExportTest(TestCase):
    """The host dashboard's earnings export — previously a 'coming soon' toast."""

    def setUp(self):
        self.host = make_verified_host()
        self.event = make_event(self.host, status=Event.Status.PUBLISHED)
        self.client = auth_client(self.host)

    def test_earnings_export_returns_a_csv(self):
        resp = self.client.get("/api/v1/analytics/host/export/csv/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/csv")
        self.assertIn("nexivo-earnings.csv", resp["Content-Disposition"])

    def test_earnings_export_lists_the_hosts_events_and_a_total(self):
        body = resp_text = self.client.get("/api/v1/analytics/host/export/csv/").content.decode()
        self.assertIn(self.event.title, body)
        self.assertIn("TOTAL", body)
        self.assertIn("Your Earnings", body)

    def test_earnings_export_never_shows_another_hosts_events(self):
        from django.contrib.auth import get_user_model
        from accounts.models import HostProfile
        User = get_user_model()
        other = User.objects.create_user(
            email="other@nexivo.test", password="pass",
            username="otherhost", role=User.Role.HOST,
        )
        HostProfile.objects.create(user=other, bank_details_verified=True)
        make_event(other, title="Someone Else Event", status=Event.Status.PUBLISHED)
        body = self.client.get("/api/v1/analytics/host/export/csv/").content.decode()
        self.assertNotIn("Someone Else Event", body)

    def test_signed_out_visitor_gets_nothing(self):
        from rest_framework.test import APIClient
        resp = APIClient().get("/api/v1/analytics/host/export/csv/")
        self.assertIn(resp.status_code, (401, 403))

    def test_attendee_export_says_who_checked_in(self):
        from analytics.services import export_bookings_csv
        csv_text = export_bookings_csv(self.event)
        self.assertIn("Checked In", csv_text)
        self.assertIn("First Check-In", csv_text)


class CreateFlowDiscoverabilityTest(TestCase):
    """
    Sponsors used to be reachable only by finding Manage on an event you had
    already made. Most hosts never got there, so it is now a step in creating
    the event — an optional one.
    """

    def setUp(self):
        self.host = make_verified_host()

    def test_create_page_has_a_sponsors_step(self):
        html = self.client.get("/events/create/").content.decode()
        self.assertIn("Sponsors", html)
        self.assertIn("addSponsorRow", html)

    def test_sponsors_step_is_clearly_optional(self):
        html = self.client.get("/events/create/").content.decode()
        self.assertIn("No sponsors? Just press Next.", html)

    def test_review_is_still_the_last_step(self):
        html = self.client.get("/events/create/").content.decode()
        self.assertIn('id="step-5"', html)
        self.assertIn("const totalSteps = 5;", html)

    def test_a_host_with_no_sponsors_sends_nothing(self):
        """Blank rows and an untouched step must not create empty sponsors."""
        html = self.client.get("/events/create/").content.decode()
        # getSponsorData skips rows with no name
        self.assertIn("if (!name) continue;", html)


def rows(resp):
    """
    DRF paginates these endpoints; an empty page is a falsy list, so a plain
    `or` fallback would hand back the envelope dict instead.

    The status check matters: a throttled request returns {"detail": ...},
    and iterating that silently yields dict keys, which fails later with a
    confusing TypeError instead of saying "you were rate limited".
    """
    assert resp.status_code == 200, f"expected 200, got {resp.status_code}: {resp.data}"
    data = resp.data
    return data["results"] if isinstance(data, dict) and "results" in data else data


class PastEventsTest(TestCase):
    """
    The browse listing drops anything whose end time has passed, so every
    event a host ever ran vanished from the site the next morning — which is
    why Cloud 9 and Temptation were nowhere to be found.
    """

    def setUp(self):
        # Throttle counters live in the cache and carry over between tests,
        # so a full run trips the anonymous rate limit on these endpoints.
        from django.core.cache import cache
        cache.clear()

        self.host = make_verified_host()
        self.past = make_event(self.host, title="CLOUD 9", status=Event.Status.PUBLISHED)
        self.past.start_datetime = timezone.now() - datetime.timedelta(days=45)
        self.past.end_datetime = timezone.now() - datetime.timedelta(days=45, hours=-6)
        self.past.tickets_sold_count = 412
        self.past.view_count = 2180
        self.past.save()

        self.future = make_event(self.host, title="NEXT ONE", status=Event.Status.PUBLISHED)

    def test_finished_event_is_served_by_the_past_endpoint(self):
        resp = self.client.get("/api/v1/events/past/")
        titles = [e["title"] for e in rows(resp)]
        self.assertIn("CLOUD 9", titles)

    def test_past_endpoint_excludes_events_still_to_come(self):
        resp = self.client.get("/api/v1/events/past/")
        titles = [e["title"] for e in rows(resp)]
        self.assertNotIn("NEXT ONE", titles)

    def test_browse_still_hides_finished_events(self):
        """The fix adds a home for them; it does not put them back in browse."""
        resp = self.client.get("/api/v1/events/")
        titles = [e["title"] for e in rows(resp)]
        self.assertNotIn("CLOUD 9", titles)

    def test_past_page_shows_no_sales_figures_to_the_public(self):
        """Visitors see that an event happened, not how it did. Ticket counts
        are the host's business and stay in the host dashboard."""
        html = self.client.get("/events/past/").content.decode()
        self.assertNotIn("tickets sold", html)
        self.assertNotIn("tickets_sold_count", html)
        self.assertNotIn("view_count", html)

    def test_a_finished_events_own_page_still_opens(self):
        self.assertEqual(self.client.get(f"/events/{self.past.slug}/").status_code, 200)

    def test_past_events_page_loads(self):
        self.assertEqual(self.client.get("/events/past/").status_code, 200)


class HostDashboardPastSectionTest(TestCase):
    """A finished event should not sit in the host's live list badged LIVE."""

    def test_dashboard_has_a_past_events_section(self):
        html = self.client.get("/dashboard/host/").content.decode()
        self.assertIn('id="host-past-section"', html)
        self.assertIn('id="host-past-list"', html)

    def test_past_section_points_the_host_at_the_public_page(self):
        html = self.client.get("/dashboard/host/").content.decode()
        self.assertIn("/events/past/", html)

    def test_dashboard_js_splits_finished_events_out(self):
        js = (settings.BASE_DIR / "static" / "js" / "dashboard.js").read_text()
        self.assertIn("renderPastHostEvents", js)
        self.assertIn("hasFinished(e.status, e.end_datetime)", js)
