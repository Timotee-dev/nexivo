"""
Tests for events: CRUD, search/filter, publish lifecycle, geolocation.
"""

import datetime

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import HostProfile, User
from events.models import Category, Event, TicketType


def make_verified_host():
    host = User.objects.create_user(
        email="host@nexivo.test", password="pass", username="host1", role=User.Role.HOST
    )
    p = HostProfile.objects.create(user=host, bank_details_verified=True, paystack_subaccount_code="ACCT_test")
    p.refresh_paid_ticket_eligibility()
    return host


def make_customer():
    return User.objects.create_user(email="cust@nexivo.test", password="pass", username="cust1", role=User.Role.CUSTOMER)


def make_event(host, **kwargs):
    defaults = dict(
        title="Test Event", description="desc",
        event_type=Event.EventType.VIRTUAL, virtual_platform="Zoom",
        start_datetime=timezone.now() + datetime.timedelta(days=5),
        end_datetime=timezone.now() + datetime.timedelta(days=5, hours=2),
        status=Event.Status.PUBLISHED,
    )
    defaults.update(kwargs)
    return Event.objects.create(host=host, **defaults)


def auth_client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


class EventListTest(TestCase):
    def setUp(self):
        # 0004_seed_categories already seeds slug "tech", so creating it again
        # trips the unique constraint.
        self.cat, _ = Category.objects.get_or_create(
            slug="tech", defaults={"name": "Tech & Innovation"}
        )
        self.host = make_verified_host()
        self.event = make_event(self.host, title="Lagos Tech Summit", category=self.cat, city="Lagos")
        TicketType.objects.create(event=self.event, name="General", price=0, quantity_total=100, quantity_remaining=100)

    def test_public_list_returns_published(self):
        resp = self.client.get("/api/v1/events/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["count"], 1)

    def test_draft_not_in_public_list(self):
        make_event(self.host, title="Draft", status=Event.Status.DRAFT)
        resp = self.client.get("/api/v1/events/")
        self.assertEqual(resp.data["count"], 1)

    def test_search_by_title(self):
        resp = self.client.get("/api/v1/events/?search=Tech")
        self.assertEqual(resp.data["count"], 1)

    def test_search_no_match(self):
        resp = self.client.get("/api/v1/events/?search=Ballet")
        self.assertEqual(resp.data["count"], 0)

    def test_filter_by_city(self):
        resp = self.client.get("/api/v1/events/?city=Lagos")
        self.assertEqual(resp.data["count"], 1)

    def test_filter_by_wrong_city(self):
        resp = self.client.get("/api/v1/events/?city=Abuja")
        self.assertEqual(resp.data["count"], 0)

    def test_trending_endpoint(self):
        resp = self.client.get("/api/v1/events/trending/")
        self.assertEqual(resp.status_code, 200)

    def test_upcoming_endpoint(self):
        resp = self.client.get("/api/v1/events/upcoming/")
        self.assertEqual(resp.status_code, 200)


class EventCRUDTest(TestCase):
    def setUp(self):
        self.host = make_verified_host()
        self.client = auth_client(self.host)

    def test_create_virtual_event(self):
        resp = self.client.post("/api/v1/events/mine/", {
            "title": "New Virtual Event", "description": "Test",
            "event_type": "virtual", "virtual_platform": "Zoom",
            "start_datetime": (timezone.now() + datetime.timedelta(days=10)).isoformat(),
            "end_datetime": (timezone.now() + datetime.timedelta(days=10, hours=2)).isoformat(),
            "ticket_types": [{"name": "Free", "price": "0", "quantity_total": 50}],
        }, format="json")
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.data["status"], "draft")

    def test_publish_event(self):
        event = make_event(self.host, status=Event.Status.DRAFT)
        TicketType.objects.create(event=event, name="Free", price=0, quantity_total=50, quantity_remaining=50)
        resp = self.client.post(f"/api/v1/events/{event.slug}/publish/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["status"], "published")

    def test_publish_with_no_ticket_tiers_is_allowed(self):
        # Publishing is deliberately one click with no gate. A host who
        # publishes before adding tiers gets a live page with nothing to buy
        # and can add tiers from the manage page; we do not block them here.
        event = make_event(self.host, status=Event.Status.DRAFT)
        resp = self.client.post(f"/api/v1/events/{event.slug}/publish/")
        self.assertEqual(resp.status_code, 200)
        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.PUBLISHED)

    def test_host_without_bank_account_can_draft_paid_event(self):
        # Building the event is not gated — only taking money is. The bank
        # account is demanded at publish, which is the point where it matters.
        unverified = User.objects.create_user(email="unv@nexivo.test", password="pass", username="unv", role=User.Role.HOST)
        HostProfile.objects.create(user=unverified)
        c = auth_client(unverified)
        resp = c.post("/api/v1/events/mine/", {
            "title": "Paid Event", "description": "Test",
            "event_type": "virtual", "virtual_platform": "Zoom",
            "start_datetime": (timezone.now() + datetime.timedelta(days=5)).isoformat(),
            "end_datetime": (timezone.now() + datetime.timedelta(days=5, hours=2)).isoformat(),
            "ticket_types": [{"name": "VIP", "price": "5000", "quantity_total": 50}],
        }, format="json")
        self.assertEqual(resp.status_code, 201)

    def test_host_without_bank_account_cannot_publish_paid_event(self):
        """The protection that actually matters: no subaccount, no selling."""
        unverified = User.objects.create_user(email="unv3@nexivo.test", password="pass", username="unv3", role=User.Role.HOST)
        HostProfile.objects.create(user=unverified)
        event = make_event(unverified, status=Event.Status.DRAFT)
        TicketType.objects.create(
            event=event, name="VIP", price=5000, is_free=False,
            quantity_total=50, quantity_remaining=50,
        )
        resp = auth_client(unverified).post(f"/api/v1/events/{event.slug}/publish/")
        self.assertEqual(resp.status_code, 400)
        event.refresh_from_db()
        self.assertEqual(event.status, Event.Status.DRAFT)

    def test_unverified_host_can_create_free_event(self):
        unverified = User.objects.create_user(email="unv2@nexivo.test", password="pass", username="unv2", role=User.Role.HOST)
        HostProfile.objects.create(user=unverified)
        c = auth_client(unverified)
        resp = c.post("/api/v1/events/mine/", {
            "title": "Free Event", "description": "Test",
            "event_type": "virtual", "virtual_platform": "Zoom",
            "start_datetime": (timezone.now() + datetime.timedelta(days=5)).isoformat(),
            "end_datetime": (timezone.now() + datetime.timedelta(days=5, hours=2)).isoformat(),
            "ticket_types": [{"name": "Free", "price": "0", "quantity_total": 100}],
        }, format="json")
        self.assertEqual(resp.status_code, 201)

    def test_other_host_cannot_edit_event(self):
        other = User.objects.create_user(email="other@nexivo.test", password="pass", username="other", role=User.Role.HOST)
        HostProfile.objects.create(user=other)
        event = make_event(self.host)
        c = auth_client(other)
        resp = c.patch(f"/api/v1/events/{event.slug}/", {"title": "Hijacked"}, format="json")
        self.assertEqual(resp.status_code, 403)


class NearbyEventsTest(TestCase):
    def setUp(self):
        host = make_verified_host()
        self.event = make_event(
            host, title="Lagos Event", event_type=Event.EventType.PHYSICAL,
            venue_name="Eko Centre", address="VI", city="Lagos",
            latitude="6.4281", longitude="3.4219",
        )
        TicketType.objects.create(event=self.event, name="Free", price=0, quantity_total=50, quantity_remaining=50)

    def test_nearby_returns_events_within_radius(self):
        resp = self.client.get("/api/v1/events/nearby/?lat=6.45&lng=3.40&radius_km=20")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.data), 1)
        self.assertIn("distance_km", resp.data[0])

    def test_nearby_excludes_distant_events(self):
        resp = self.client.get("/api/v1/events/nearby/?lat=9.0574&lng=7.4898&radius_km=10")  # Abuja
        self.assertEqual(len(resp.data), 0)

    def test_nearby_missing_params(self):
        resp = self.client.get("/api/v1/events/nearby/")
        self.assertEqual(resp.status_code, 400)


class TicketTypeUpdateTest(TestCase):
    """
    Regression tests for the host manage page, which PATCHes tiers directly.
    Both of these were live bugs.
    """

    def setUp(self):
        self.host = make_verified_host()
        self.event = make_event(self.host, status=Event.Status.PUBLISHED)
        self.tier = TicketType.objects.create(
            event=self.event, name="Regular", price=3500, is_free=False,
            quantity_total=100, quantity_remaining=71,
        )
        self.client = auth_client(self.host)

    def test_closing_sales_does_not_turn_a_paid_tier_free(self):
        """
        validate() read attrs.get("price", 0), so a PATCH that did not include
        a price saw 0 and flipped is_free to True — which also let the event
        past the bank-account check on publish.
        """
        resp = self.client.patch(
            f"/api/v1/events/ticket-types/{self.tier.id}/",
            {"is_active": False}, format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.tier.refresh_from_db()
        self.assertFalse(self.tier.is_active)
        self.assertFalse(self.tier.is_free)
        self.assertEqual(self.tier.price, 3500)

    def test_setting_price_to_zero_still_marks_free(self):
        resp = self.client.patch(
            f"/api/v1/events/ticket-types/{self.tier.id}/",
            {"price": "0"}, format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.tier.refresh_from_db()
        self.assertTrue(self.tier.is_free)

    def test_raising_quantity_total_releases_the_difference(self):
        """quantity_remaining is read-only, so the delta has to be applied."""
        resp = self.client.patch(
            f"/api/v1/events/ticket-types/{self.tier.id}/",
            {"quantity_total": 150}, format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.tier.refresh_from_db()
        self.assertEqual(self.tier.quantity_total, 150)
        self.assertEqual(self.tier.quantity_remaining, 121)  # 71 + 50

    def test_lowering_quantity_total_never_goes_negative(self):
        resp = self.client.patch(
            f"/api/v1/events/ticket-types/{self.tier.id}/",
            {"quantity_total": 5}, format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.tier.refresh_from_db()
        self.assertEqual(self.tier.quantity_remaining, 0)

    def test_sold_count_survives_a_quantity_change(self):
        before = self.tier.quantity_total - self.tier.quantity_remaining
        self.client.patch(
            f"/api/v1/events/ticket-types/{self.tier.id}/",
            {"quantity_total": 120}, format="json",
        )
        self.tier.refresh_from_db()
        after = self.tier.quantity_total - self.tier.quantity_remaining
        self.assertEqual(before, after)

    def test_another_host_cannot_touch_the_tier(self):
        intruder = User.objects.create_user(
            email="intruder@nexivo.test", password="pass",
            username="intruder", role=User.Role.HOST,
        )
        HostProfile.objects.create(user=intruder)
        resp = auth_client(intruder).patch(
            f"/api/v1/events/ticket-types/{self.tier.id}/",
            {"price": "1"}, format="json",
        )
        self.assertEqual(resp.status_code, 403)
        self.tier.refresh_from_db()
        self.assertEqual(self.tier.price, 3500)


class EventDetailSerializerSponsorsTest(TestCase):
    """
    get_sponsors was defined on EventListSerializer, which has no sponsors
    field, while EventDetailSerializer declared the field with no method — so
    event detail, event create and publish all returned 500.
    """

    def setUp(self):
        self.host = make_verified_host()
        self.event = make_event(self.host, status=Event.Status.PUBLISHED)

    def test_event_detail_api_does_not_500(self):
        resp = self.client.get(f"/api/v1/events/{self.event.slug}/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("sponsors", resp.data)
        self.assertEqual(resp.data["sponsors"], [])

    def test_inactive_sponsors_are_hidden(self):
        from events.models import EventSponsor
        EventSponsor.objects.create(event=self.event, name="Shown", is_active=True)
        EventSponsor.objects.create(event=self.event, name="Hidden", is_active=False)
        resp = self.client.get(f"/api/v1/events/{self.event.slug}/")
        names = [s["name"] for s in resp.data["sponsors"]]
        self.assertEqual(names, ["Shown"])

    def test_publish_does_not_500(self):
        event = make_event(self.host, title="Draft One", status=Event.Status.DRAFT)
        resp = auth_client(self.host).post(f"/api/v1/events/{event.slug}/publish/")
        self.assertEqual(resp.status_code, 200)


class EventSponsorCreateTest(TestCase):
    """The add-sponsor form posts multipart; DRF turns a missing boolean into
    False there, which silently created every sponsor inactive (= invisible)."""

    def setUp(self):
        self.host = make_verified_host()
        self.event = make_event(self.host, status=Event.Status.PUBLISHED)
        self.client = auth_client(self.host)

    def test_multipart_sponsor_is_active_by_default(self):
        resp = self.client.post(
            f"/api/v1/events/{self.event.slug}/sponsors/",
            {"name": "Eunice Wears", "tier": "major"},
            format="multipart",
        )
        self.assertEqual(resp.status_code, 201)
        self.assertTrue(resp.data["is_active"])

    def test_multipart_sponsor_shows_on_the_event(self):
        self.client.post(
            f"/api/v1/events/{self.event.slug}/sponsors/",
            {"name": "Eunice Wears", "tier": "major"},
            format="multipart",
        )
        resp = self.client.get(f"/api/v1/events/{self.event.slug}/")
        self.assertEqual([s["name"] for s in resp.data["sponsors"]], ["Eunice Wears"])

    def test_sponsor_can_still_be_created_inactive_on_purpose(self):
        resp = self.client.post(
            f"/api/v1/events/{self.event.slug}/sponsors/",
            {"name": "Hidden", "tier": "partner", "is_active": False},
            format="multipart",
        )
        self.assertEqual(resp.status_code, 201)
        self.assertFalse(resp.data["is_active"])

    def test_another_host_cannot_add_a_sponsor(self):
        intruder = User.objects.create_user(
            email="sp-intruder@nexivo.test", password="pass",
            username="spintruder", role=User.Role.HOST,
        )
        HostProfile.objects.create(user=intruder)
        resp = auth_client(intruder).post(
            f"/api/v1/events/{self.event.slug}/sponsors/",
            {"name": "Not mine", "tier": "partner"}, format="multipart",
        )
        self.assertEqual(resp.status_code, 403)


class EventDetailFromPriceTest(TestCase):
    """The mobile sticky bar advertised ticket_types.first — the lowest
    display_order — so a closed first-wave tier kept showing its price."""

    def setUp(self):
        self.host = make_verified_host()
        self.event = make_event(self.host, status=Event.Status.PUBLISHED)
        self.closed = TicketType.objects.create(
            event=self.event, name="First wave", price=2500, is_free=False,
            quantity_total=100, quantity_remaining=29,
            is_active=False, display_order=1,
        )
        self.open_tier = TicketType.objects.create(
            event=self.event, name="Regular", price=3500, is_free=False,
            quantity_total=800, quantity_remaining=800,
            is_active=True, display_order=2,
        )
        TicketType.objects.create(
            event=self.event, name="Late bird", price=6000, is_free=False,
            quantity_total=300, quantity_remaining=300,
            is_active=True, display_order=3,
        )

    def _bar_price(self, resp):
        """Just the mobile sticky bar's price, not the whole page — closed
        tiers legitimately appear elsewhere in the markup."""
        html = resp.content.decode()
        start = html.index('id="mobile-bar-price"')
        return html[start:html.index("</div>", start)]

    def test_from_price_skips_the_closed_tier(self):
        resp = self.client.get(f"/events/{self.event.slug}/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["from_tier"], self.open_tier)
        bar = self._bar_price(resp)
        self.assertIn("3500", bar)
        self.assertNotIn("2500", bar)

    def test_from_price_skips_a_sold_out_tier(self):
        self.open_tier.quantity_remaining = 0
        self.open_tier.save(update_fields=["quantity_remaining"])
        resp = self.client.get(f"/events/{self.event.slug}/")
        self.assertEqual(resp.context["from_tier"].name, "Late bird")

    def test_no_tier_on_sale_marks_the_bar_sold_out(self):
        self.event.ticket_types.update(is_active=False)
        resp = self.client.get(f"/events/{self.event.slug}/")
        self.assertIsNone(resp.context["from_tier"])
        self.assertContains(resp, 'data-soldout="1"')
        self.assertContains(resp, "Sold out")

    def test_reopening_the_cheap_tier_brings_its_price_back(self):
        self.closed.is_active = True
        self.closed.save(update_fields=["is_active"])
        resp = self.client.get(f"/events/{self.event.slug}/")
        self.assertEqual(resp.context["from_tier"], self.closed)
