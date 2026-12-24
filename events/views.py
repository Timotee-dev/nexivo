import logging

from django.db import transaction
from django.db.models import Case, Count, F, IntegerField, Q, When
from django.utils import timezone
from rest_framework.parsers import JSONParser, MultiPartParser, FormParser
from rest_framework import generics, status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import AuditLog
from core.permissions import IsHostOrSuperAdmin, IsOwnerOrSuperAdmin, IsVerifiedHost, ReadOnlyOrSuperAdmin
from events.filters import EventFilter
from events.geo import nearby_event_ids
from events.models import EventSponsor, Category, Event, EventGallery, TicketType
from events.serializers import (
    CategorySerializer,
    EventCreateSerializer,
    EventDetailSerializer,
    EventGallerySerializer,
    EventListSerializer,
    EventModerationSerializer,
    TicketTypeSerializer, EventSponsorSerializer,
)

logger = logging.getLogger("nexivo")


class CategoryListCreateView(generics.ListCreateAPIView):
    """GET (public, active only) / POST (super admin only) categories."""

    serializer_class = CategorySerializer
    permission_classes = [ReadOnlyOrSuperAdmin]

    def get_queryset(self):
        qs = Category.objects.annotate(event_count=Count("events"))
        if not (self.request.user.is_authenticated and self.request.user.is_super_admin):
            qs = qs.filter(is_active=True)
        return qs


class CategoryDetailView(generics.RetrieveUpdateDestroyAPIView):
    queryset = Category.objects.annotate(event_count=Count("events"))
    serializer_class = CategorySerializer
    permission_classes = [ReadOnlyOrSuperAdmin]
    lookup_field = "slug"


class EventListView(generics.ListAPIView):
    """
    GET /api/v1/events/
    Public search & browse endpoint. Supports filtering (events.filters.EventFilter),
    free-text search (?search=), and ordering (?ordering=-start_datetime,price).
    Only published, non-past events are shown to the public; hosts see their own
    drafts via /events/mine/, super admin sees everything via ?status=.
    """

    serializer_class = EventListSerializer
    permission_classes = [AllowAny]
    filterset_class = EventFilter
    search_fields = ["title", "short_description", "description", "venue_name", "city"]
    ordering_fields = ["start_datetime", "created_at", "tickets_sold_count", "average_rating"]
    ordering = ["start_datetime"]

    def get_queryset(self):
        qs = Event.objects.select_related("host", "host__host_profile", "category").prefetch_related("ticket_types")

        user = self.request.user
        if user.is_authenticated and user.is_super_admin and self.request.query_params.get("status"):
            qs = qs.filter(status=self.request.query_params["status"])
        else:
            # Only show published events that haven't ended yet
            qs = qs.filter(status=Event.Status.PUBLISHED, end_datetime__gte=timezone.now())

        return qs


class TrendingEventsView(generics.ListAPIView):
    """GET /api/v1/events/trending/ — ranked by recent ticket sales velocity."""

    serializer_class = EventListSerializer
    permission_classes = [AllowAny]

    def get_queryset(self):
        return (
            Event.objects.filter(status=Event.Status.PUBLISHED, end_datetime__gte=timezone.now())
            .select_related("host", "host__host_profile", "category")
            .prefetch_related("ticket_types")
            .order_by("-tickets_sold_count", "-view_count")[:20]
        )


class UpcomingEventsView(generics.ListAPIView):
    """
    GET /api/v1/events/upcoming/
    Events in UPCOMING status — announced by host but ticket sales not yet open.
    These are NOT shown on the home page; they live on their own /upcoming/ section.
    """

    serializer_class = EventListSerializer
    permission_classes = [AllowAny]

    def get_queryset(self):
        return (
            Event.objects.filter(status=Event.Status.UPCOMING, end_datetime__gte=timezone.now())
            .select_related("host", "host__host_profile", "category")
            .prefetch_related("ticket_types")
            .order_by("start_datetime")
        )


class PastEventsView(generics.ListAPIView):
    """
    GET /api/v1/events/past/
    Events that have already happened.

    The browse listing hides anything whose end time has passed, so every
    event a host ever ran disappeared from the site the morning after. That
    left the platform looking like it had never done anything, which is the
    opposite of what a promoter deciding whether to trust it needs to see.
    """

    serializer_class = EventListSerializer
    permission_classes = [AllowAny]

    def get_queryset(self):
        return (
            Event.objects.filter(
                status__in=[Event.Status.PUBLISHED, Event.Status.COMPLETED],
                end_datetime__lt=timezone.now(),
            )
            .select_related("host", "host__host_profile", "category")
            .prefetch_related("ticket_types")
            .order_by("-start_datetime")
        )


class FeaturedEventsView(generics.ListAPIView):
    """GET /api/v1/events/featured/ — super-admin-curated featured events."""

    serializer_class = EventListSerializer
    permission_classes = [AllowAny]

    def get_queryset(self):
        now = timezone.now()
        return (
            Event.objects.filter(
                status=Event.Status.PUBLISHED, is_featured=True,
            )
            .filter(Q(featured_until__isnull=True) | Q(featured_until__gte=now))
            .select_related("host", "host__host_profile", "category")
            .prefetch_related("ticket_types")
            .order_by("-created_at")
        )


class NearbyEventsView(APIView):
    """
    GET /api/v1/events/nearby/?lat=&lng=&radius_km=50
    Returns published physical/hybrid events within radius_km of the given point,
    sorted by distance ascending.
    """

    permission_classes = [AllowAny]

    def get(self, request):
        lat = request.query_params.get("lat")
        lng = request.query_params.get("lng")
        if not lat or not lng:
            return Response(
                {"detail": "lat and lng query parameters are required."}, status=400
            )

        try:
            radius_km = float(request.query_params.get("radius_km", 50))
        except ValueError:
            radius_km = 50

        base_qs = Event.objects.filter(
            status=Event.Status.PUBLISHED,
            end_datetime__gte=timezone.now(),
            event_type__in=[Event.EventType.PHYSICAL, Event.EventType.HYBRID],
        ).select_related("host", "host__host_profile", "category").prefetch_related("ticket_types")

        try:
            ranked = nearby_event_ids(base_qs, lat, lng, radius_km)
        except (TypeError, ValueError):
            return Response({"detail": "lat/lng must be valid decimal coordinates."}, status=400)

        distance_by_id = dict(ranked)
        events = {e.id: e for e in base_qs.filter(id__in=distance_by_id.keys())}

        ordered_events = []
        for event_id, distance in ranked:
            event = events.get(event_id)
            if event:
                event.distance_km = distance
                ordered_events.append(event)

        serializer = EventListSerializer(ordered_events, many=True, context={"request": request})
        return Response(serializer.data)


class RecommendedEventsView(generics.ListAPIView):
    """
    GET /api/v1/events/recommended/
    For authenticated customers: ranks events by matches against the
    customer's preferred categories and followed hosts. Falls back to
    trending events for anonymous users or customers with no preferences set.
    """

    serializer_class = EventListSerializer
    permission_classes = [AllowAny]

    def get_queryset(self):
        base = (
            Event.objects.filter(status=Event.Status.PUBLISHED, end_datetime__gte=timezone.now())
            .select_related("host", "host__host_profile", "category")
            .prefetch_related("ticket_types")
        )

        user = self.request.user
        profile = getattr(user, "customer_profile", None) if user.is_authenticated else None
        if not profile:
            return base.order_by("-tickets_sold_count")[:20]

        preferred_category_ids = list(profile.preferred_categories.values_list("id", flat=True))
        followed_host_ids = list(profile.followed_hosts.values_list("id", flat=True))

        if not preferred_category_ids and not followed_host_ids:
            return base.order_by("-tickets_sold_count")[:20]

        return (
            base.annotate(
                relevance=Case(
                    When(category_id__in=preferred_category_ids, host_id__in=followed_host_ids, then=2),
                    When(Q(category_id__in=preferred_category_ids) | Q(host_id__in=followed_host_ids), then=1),
                    default=0,
                    output_field=IntegerField(),
                )
            )
            .order_by("-relevance", "start_datetime")[:20]
        )


class EventDetailView(generics.RetrieveUpdateDestroyAPIView):
    """
    GET (public, increments view_count) / PATCH / DELETE (owner host or super admin)
    /api/v1/events/<slug>/
    """

    queryset = Event.objects.select_related("host", "host__host_profile", "category").prefetch_related(
        "ticket_types", "gallery_images"
    )
    lookup_field = "slug"
    owner_field = "host"

    def get_serializer_class(self):
        return EventDetailSerializer

    def get_permissions(self):
        if self.request.method in ("GET",):
            return [AllowAny()]
        return [IsAuthenticated(), IsOwnerOrSuperAdmin()]

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        Event.objects.filter(pk=instance.pk).update(view_count=F("view_count") + 1)
        instance.refresh_from_db(fields=["view_count"])
        serializer = self.get_serializer(instance, context={"request": request})
        return Response(serializer.data)

    def destroy(self, request, *args, **kwargs):
        """
        An event that has sold tickets cannot be deleted.

        Deleting used to cascade to every booking, ticket and payment record
        on the event — on 26 Nov that wiped a live event's paid buyers and
        their tickets had to be rebuilt from Cloudinary. Now the host is told
        to unpublish instead; buyers keep their tickets and the money trail
        stays intact. An event with no sales deletes as before, taking its
        abandoned (never paid) checkouts with it.
        """
        from django.db import transaction
        from django.db.models import ProtectedError
        from bookings.models import Booking
        from payments.models import Payment

        instance = self.get_object()
        paid = (
            Booking.objects.filter(event=instance, status=Booking.Status.CONFIRMED).exists()
            or Payment.objects.filter(booking__event=instance,
                                      status=Payment.Status.SUCCESSFUL).exists()
        )
        if paid:
            return Response(
                {"detail": "This event has sold tickets, so it can't be deleted — "
                           "people who paid would lose their tickets. Unpublish it "
                           "instead, or contact Nexivo support."},
                status=status.HTTP_409_CONFLICT,
            )
        try:
            with transaction.atomic():
                unpaid = Booking.objects.filter(event=instance)
                Payment.objects.filter(booking__in=unpaid).delete()
                from tickets.models import Ticket
                Ticket.objects.filter(event=instance).delete()
                unpaid.delete()
                self.perform_destroy(instance)
        except ProtectedError:
            return Response(
                {"detail": "This event still has ticket records attached, so it "
                           "can't be deleted. Unpublish it instead."},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)

    def perform_destroy(self, instance):
        AuditLog.objects.create(
            actor=self.request.user, action=AuditLog.Action.EVENT_DELETED,
            target_model="Event", target_id=str(instance.id),
            metadata={"title": instance.title},
        )
        instance.delete()


class MyEventsView(generics.ListCreateAPIView):
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    """
    GET /api/v1/events/mine/ — host's own events, any status.
    POST /api/v1/events/mine/ — create a new event (host must be verified to
    attach paid ticket types; free-only events are allowed before verification).
    """

    permission_classes = [IsAuthenticated, IsHostOrSuperAdmin]
    filterset_class = EventFilter

    def get_serializer_class(self):
        return EventCreateSerializer if self.request.method == "POST" else EventListSerializer

    def get_queryset(self):
        return (
            Event.objects.filter(host=self.request.user)
            .select_related("category")
            .prefetch_related("ticket_types")
            .order_by("-created_at")
        )

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        import json
        tt_raw = request.data.get('ticket_types')
        ticket_types = []
        if isinstance(tt_raw, str):
            try:
                ticket_types = json.loads(tt_raw)
            except Exception:
                ticket_types = []
        elif isinstance(tt_raw, list):
            ticket_types = tt_raw
        request._ticket_types_parsed = ticket_types

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.perform_create(serializer)
        return Response(serializer.data, status=201)

    @transaction.atomic
    def perform_create(self, serializer):
        event = serializer.save()

        from events.models import TicketType
        for tt_data in getattr(self.request, '_ticket_types_parsed', []):
            if not tt_data.get('name'):
                continue
            price = float(str(tt_data.get('price', 0) or 0))
            qty = int(str(tt_data.get('quantity_total', 0) or 0))
            TicketType.objects.create(
                event=event,
                name=tt_data.get('name', ''),
                price=price,
                quantity_total=qty,
                quantity_remaining=qty,
                max_per_order=int(str(tt_data.get('max_per_order', 10) or 10)),
                description=tt_data.get('description', '') or '',
                is_free=price == 0,
                is_active=True,
            )

        AuditLog.objects.create(
            actor=self.request.user, action=AuditLog.Action.EVENT_CREATED,
            target_model="Event", target_id=str(event.id), metadata={"title": event.title},
        )

        # Let Nexora know a host just created an event.
        try:
            from notifications.tasks import queue_admin_new_event_alert
            queue_admin_new_event_alert(event)
        except Exception:
            pass


PUBLISHABLE_STATUSES = (
    Event.Status.DRAFT,
    Event.Status.PENDING_REVIEW,
    # UPCOMING is included so events announced under the old two-step flow,
    # which are stranded and cannot sell a ticket, can still be put live.
    Event.Status.UPCOMING,
)


def _blocking_bank_account_error(request, event):
    """
    Paid events cannot go live until the host has a Paystack subaccount —
    otherwise money would be collected with nowhere to pay the host.
    Returns an error Response, or None when it is safe to publish.
    """
    has_paid_tickets = event.ticket_types.filter(is_free=False, price__gt=0).exists()
    if not has_paid_tickets or request.user.is_super_admin:
        return None

    host_profile = getattr(request.user, "host_profile", None)
    if host_profile and host_profile.paystack_subaccount_code:
        return None

    return Response(
        {"detail": "Please save your bank account before publishing a paid event. "
                   "Go to Dashboard → Bank Account."},
        status=400,
    )


class EventPublishView(APIView):
    """
    POST /api/v1/events/<slug>/publish/
    Publishes an event in one step: it becomes visible AND ticket sales open.

    This used to only announce the event (→ UPCOMING), leaving a second
    "Go Live" click to actually open sales. Hosts consistently missed that
    second step and their events never sold anything, so the two steps are
    now collapsed into this one.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, slug):
        event = generics.get_object_or_404(Event, slug=slug)
        if event.host != request.user and not request.user.is_super_admin:
            raise PermissionDenied("You do not own this event.")

        if event.status == Event.Status.PUBLISHED:
            # Already live — treat as success so a double click is harmless.
            return Response(EventDetailSerializer(event, context={"request": request}).data)

        if event.status not in PUBLISHABLE_STATUSES:
            return Response(
                {"detail": f"Cannot publish an event with status '{event.status}'."}, status=400
            )

        blocked = _blocking_bank_account_error(request, event)
        if blocked:
            return blocked

        event.publish()  # → PUBLISHED, tickets on sale

        # Send the host the selling guide the first time an event goes live.
        # Most events that sell nothing were simply never shared anywhere, and
        # this is the one moment the host is paying attention. Queued, so it
        # never slows down or breaks publishing.
        try:
            from notifications.tasks import queue_host_publish_guide
            queue_host_publish_guide(event)
        except Exception as exc:
            logger.error("Could not queue publish guide for %s: %s", event.slug, exc)

        return Response(EventDetailSerializer(event, context={"request": request}).data)


class EventGoLiveView(EventPublishView):
    """
    POST /api/v1/events/<slug>/go-live/

    Kept as an alias of the publish endpoint. Publishing is now one step, but
    browsers with the old dashboard JS cached still call this URL, and events
    created under the old flow may still be sitting at UPCOMING. Both must
    keep working, so this does exactly what publish/ does.
    """


class EventAnnounceView(APIView):
    """
    POST /api/v1/events/<slug>/announce/
    Announce an event without opening ticket sales: Draft → Upcoming.

    It shows in the Upcoming section of the site, but nothing is on sale,
    so this needs no bank account. The host publishes it later, from the
    dashboard, when they are ready to sell.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, slug):
        event = generics.get_object_or_404(Event, slug=slug)
        if event.host != request.user and not request.user.is_super_admin:
            raise PermissionDenied("You do not own this event.")

        if event.status == Event.Status.UPCOMING:
            # Already announced — a second click is harmless.
            return Response(EventDetailSerializer(event, context={"request": request}).data)

        if event.status not in (Event.Status.DRAFT, Event.Status.PENDING_REVIEW):
            return Response(
                {"detail": f"Cannot announce an event with status '{event.status}'."}, status=400
            )

        event.announce()  # → UPCOMING, nothing on sale
        return Response(EventDetailSerializer(event, context={"request": request}).data)


class EventModerationView(generics.UpdateAPIView):
    """PATCH /api/v1/events/<slug>/moderate/ — super-admin-only suspend/feature toggle."""

    queryset = Event.objects.all()
    serializer_class = EventModerationSerializer
    lookup_field = "slug"

    def get_permissions(self):
        from core.permissions import IsSuperAdmin
        return [IsAuthenticated(), IsSuperAdmin()]

    def perform_update(self, serializer):
        old_status = serializer.instance.status
        event = serializer.save()
        if event.status != old_status:
            AuditLog.objects.create(
                actor=self.request.user, action=AuditLog.Action.EVENT_DELETED
                if event.status == Event.Status.CANCELLED else AuditLog.Action.SETTINGS_CHANGED,
                target_model="Event", target_id=str(event.id),
                metadata={"old_status": old_status, "new_status": event.status},
            )


class TicketTypeListCreateView(generics.ListCreateAPIView):
    """
    GET (public) / POST (event owner host, must be verified for paid types)
    /api/v1/events/<slug>/ticket-types/
    """

    serializer_class = TicketTypeSerializer

    def get_permissions(self):
        return [AllowAny()] if self.request.method == "GET" else [IsAuthenticated()]

    def get_event(self):
        return generics.get_object_or_404(Event, slug=self.kwargs["slug"])

    def get_queryset(self):
        return self.get_event().ticket_types.all().order_by("display_order", "price")

    def perform_create(self, serializer):
        event = self.get_event()
        if event.host != self.request.user and not self.request.user.is_super_admin:
            raise PermissionDenied("You do not own this event.")

        is_paid = not serializer.validated_data.get("is_free") and serializer.validated_data.get("price", 0) > 0
        if is_paid:
            profile = getattr(self.request.user, "host_profile", None)
            if not (profile and profile.can_sell_paid_tickets):
                raise PermissionDenied(
                    "Add your bank account before creating paid ticket types."
                )

        serializer.save(event=event, quantity_remaining=serializer.validated_data["quantity_total"])


class TicketTypeDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = TicketTypeSerializer
    permission_classes = [IsAuthenticated]
    queryset = TicketType.objects.select_related("event")

    def check_object_permissions(self, request, obj):
        super().check_object_permissions(request, obj)
        if obj.event.host != request.user and not request.user.is_super_admin:
            raise PermissionDenied("You do not own this event.")

    def perform_update(self, serializer):
        # Same rule as creating: no paid price until the host's payout account
        # exists, or buyers' money would arrive with no split to the host.
        tt = serializer.instance
        data = serializer.validated_data
        is_free = data.get("is_free", tt.is_free)
        price = data.get("price", tt.price) or 0
        if not is_free and price > 0:
            profile = getattr(tt.event.host, "host_profile", None)
            if not (profile and profile.can_sell_paid_tickets):
                raise PermissionDenied("Add your bank account before setting a price on tickets.")
        serializer.save()


class EventSponsorListCreateView(generics.ListCreateAPIView):
    """
    GET (public) / POST (event owner)
    /api/v1/events/<slug>/sponsors/

    Who backed this event. Public on read so attendees can see the credit,
    and so a host can show a prospective sponsor exactly where their name
    will appear.
    """

    serializer_class = EventSponsorSerializer

    def get_permissions(self):
        return [AllowAny()] if self.request.method == "GET" else [IsAuthenticated()]

    def get_event(self):
        return generics.get_object_or_404(Event, slug=self.kwargs["slug"])

    def get_queryset(self):
        qs = self.get_event().sponsors.all()
        if self.request.method == "GET" and not self.request.user.is_authenticated:
            qs = qs.filter(is_active=True)
        return qs

    def perform_create(self, serializer):
        event = self.get_event()
        if event.host != self.request.user and not self.request.user.is_super_admin:
            raise PermissionDenied("You do not own this event.")
        serializer.save(event=event)


class EventSponsorDetailView(generics.RetrieveUpdateDestroyAPIView):
    """PATCH/DELETE /api/v1/events/sponsors/<uuid:pk>/ — event owner only."""

    serializer_class = EventSponsorSerializer
    permission_classes = [IsAuthenticated]
    queryset = EventSponsor.objects.select_related("event")

    def check_object_permissions(self, request, obj):
        super().check_object_permissions(request, obj)
        if obj.event.host != request.user and not request.user.is_super_admin:
            raise PermissionDenied("You do not own this event.")


class EventGalleryView(generics.ListCreateAPIView):
    """GET (public) / POST (event owner) /api/v1/events/<slug>/gallery/"""

    serializer_class = EventGallerySerializer

    def get_permissions(self):
        return [AllowAny()] if self.request.method == "GET" else [IsAuthenticated()]

    def get_event(self):
        return generics.get_object_or_404(Event, slug=self.kwargs["slug"])

    def get_queryset(self):
        return self.get_event().gallery_images.all()

    def perform_create(self, serializer):
        event = self.get_event()
        if event.host != self.request.user and not self.request.user.is_super_admin:
            raise PermissionDenied("You do not own this event.")
        serializer.save(event=event)


class ToggleFavoriteView(APIView):
    """POST /api/v1/events/<slug>/favorite/ — toggles favorite for the authenticated customer."""

    permission_classes = [IsAuthenticated]

    def post(self, request, slug):
        event = generics.get_object_or_404(Event, slug=slug)
        profile = getattr(request.user, "customer_profile", None)
        if not profile:
            return Response({"detail": "Only customers can favorite events."}, status=403)

        if profile.favorite_events.filter(pk=event.pk).exists():
            profile.favorite_events.remove(event)
            Event.objects.filter(pk=event.pk).update(favorite_count=F("favorite_count") - 1)
            favorited = False
        else:
            profile.favorite_events.add(event)
            Event.objects.filter(pk=event.pk).update(favorite_count=F("favorite_count") + 1)
            favorited = True

        return Response({"favorited": favorited})