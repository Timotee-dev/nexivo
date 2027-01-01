from datetime import timedelta

from django.db.models import Count, Q
from django.shortcuts import render
from django.utils import timezone
from rest_framework import serializers
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.generics import ListAPIView

from core.permissions import IsSuperAdmin
from scout.models import Lead, SearchRun

DM_TEXT = ("Hi {name}! I saw {what} and wanted to put Nexivo on your radar for your next event 🎟️\n\n"
           "Your ticket money goes straight to your bank (next business day), we only take 5% (3% from your 3rd "
           "event), free events are free, and every buyer gets a QR ticket you scan at the gate with your phone.\n\n"
           "You can set up your event in about 3 minutes: https://nexivo.com.ng/auth/register/?ref=scout\n"
           "Happy to help if you have any questions!")


def dm_text(lead):
    name = (lead.name.split()[0] if lead.name and len(lead.name) < 40 else "") or "there"
    hint = lead.event_hint if lead.event_hint and "instagram" not in lead.event_hint.lower() else "your page"
    return DM_TEXT.format(name=name, what=hint[:80])


class LeadSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    source_label = serializers.CharField(source="get_source_display", read_only=True)
    dm_text = serializers.SerializerMethodField()

    class Meta:
        model = Lead
        fields = ["id", "name", "email", "phone", "instagram", "website", "source", "source_label", "source_url",
                  "event_hint", "city", "country", "score", "status", "status_label", "emailed_at",
                  "followed_up_at", "replied_at", "created_at", "last_error", "dm_text"]
        read_only_fields = [f for f in fields if f != "status"]

    def get_dm_text(self, obj):
        return dm_text(obj) if obj.instagram else ""


class Pages(PageNumberPagination):
    page_size = 50


class LeadListView(ListAPIView):
    permission_classes = [IsAuthenticated, IsSuperAdmin]
    serializer_class = LeadSerializer
    pagination_class = Pages
    filter_backends = []

    def get_queryset(self):
        qs = Lead.objects.all()
        p = self.request.query_params
        if p.get("status"):
            qs = qs.filter(status__in=p["status"].split(","))
        if p.get("source"):
            qs = qs.filter(source=p["source"])
        if p.get("q"):
            q = p["q"]
            qs = qs.filter(Q(name__icontains=q) | Q(email__icontains=q) | Q(instagram__icontains=q)
                           | Q(city__icontains=q) | Q(event_hint__icontains=q))
        return qs.order_by("-score", "-created_at")


class LeadUpdateView(APIView):
    permission_classes = [IsAuthenticated, IsSuperAdmin]
    ALLOWED = {Lead.Status.DMED, Lead.Status.REPLIED, Lead.Status.SKIPPED, Lead.Status.JOINED,
               Lead.Status.NEW, Lead.Status.NO_EMAIL, Lead.Status.UNSUBSCRIBED}

    def patch(self, request, pk):
        lead = Lead.objects.filter(pk=pk).first()
        if not lead:
            return Response({"detail": "Not found."}, status=404)
        status = request.data.get("status")
        if status not in self.ALLOWED:
            return Response({"detail": "That status can't be set by hand."}, status=400)
        if status == Lead.Status.NEW and not lead.email:
            return Response({"detail": "This organiser has no email to send to."}, status=400)
        lead.status = status
        if status == Lead.Status.REPLIED and not lead.replied_at:
            lead.replied_at = timezone.now()
        lead.save(update_fields=["status", "replied_at", "updated_at"])
        return Response(LeadSerializer(lead).data)


class ScoutSummaryView(APIView):
    permission_classes = [IsAuthenticated, IsSuperAdmin]

    def get(self, request):
        from scout.outreach import get_sender, sent_today
        from scout.search import available
        from django.conf import settings
        by_status = dict(Lead.objects.values_list("status").annotate(n=Count("id")))
        by_source = dict(Lead.objects.values_list("source").annotate(n=Count("id")))
        week = timezone.now() - timedelta(days=7)
        sender = get_sender()
        return Response({
            "total": sum(by_status.values()),
            "by_status": by_status,
            "by_source": by_source,
            "found_this_week": Lead.objects.filter(created_at__gte=week).count(),
            "emailed_today": sent_today(),
            "daily_limit": settings.SCOUT_DAILY_LIMIT,
            "sender": sender.name if sender else "",
            "search_engines": available(),
            "search_engine": available()[0],
            "enabled": settings.SCOUT_ENABLED,
            "searches_done": SearchRun.objects.count(),
            "last_search": SearchRun.objects.order_by("-ran_at").values("query", "ran_at", "new_leads", "provider",
                                                                         "results").first(),
        })


class ScoutRunNowView(APIView):
    """Start a search now (normally the finder runs by itself every hour)."""
    permission_classes = [IsAuthenticated, IsSuperAdmin]

    def post(self, request):
        from scout.jobs import start_search
        started = start_search()
        return Response({"result": "Searching now. New organisers appear here within a few minutes."
                         if started else "A search is already running. Check back in a few minutes."})


def unsubscribe(request, token):
    lead = Lead.objects.filter(unsubscribe_token=token).first()
    if lead:
        q = Lead.objects.filter(email__iexact=lead.email) if lead.email else Lead.objects.filter(pk=lead.pk)
        q.update(status=Lead.Status.UNSUBSCRIBED)
    return render(request, "frontend/scout_unsubscribed.html", {"found": bool(lead)})


def organisers_page(request):
    return render(request, "frontend/nexora_organisers.html")
