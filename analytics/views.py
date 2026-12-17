from django.http import HttpResponse
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core.permissions import IsHostOrSuperAdmin, IsSuperAdmin
from events.models import Event


class HostDashboardView(APIView):
    permission_classes = [IsAuthenticated, IsHostOrSuperAdmin]

    def get(self, request):
        from analytics.services import host_dashboard
        return Response(host_dashboard(request.user))


class EventAnalyticsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, event_id):
        from analytics.services import event_analytics
        event = Event.objects.get(pk=event_id)
        if event.host != request.user and not request.user.is_super_admin:
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("You do not own this event.")
        return Response(event_analytics(event))


class PlatformDashboardView(APIView):
    permission_classes = [IsAuthenticated, IsSuperAdmin]

    def get(self, request):
        from analytics.services import platform_dashboard
        return Response(platform_dashboard())


class NexoraDashboardView(APIView):
    """Everything on the platform, for the owner's /nexora/ command centre."""
    permission_classes = [IsAuthenticated, IsSuperAdmin]

    def get(self, request):
        from analytics.nexora import nexora_dashboard
        try:
            days = int(request.query_params.get("days", 30))
        except ValueError:
            days = 30
        days = max(1, min(days, 365))
        return Response(nexora_dashboard(days=days))


class ExportBookingsCSVView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, event_id):
        from analytics.services import export_bookings_csv
        event = Event.objects.get(pk=event_id)
        if event.host != request.user and not request.user.is_super_admin:
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("You do not own this event.")
        csv_data = export_bookings_csv(event)
        response = HttpResponse(csv_data, content_type="text/csv")
        response["Content-Disposition"] = f'attachment; filename="bookings-{event.slug}.csv"'
        return response


class ExportHostEarningsCSVView(APIView):
    """
    GET /api/v1/analytics/host/export/csv/

    Every event this host has run and what each one earned them. Scoped to
    the requesting host, so it can never return another host's figures.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not request.user.is_host and not request.user.is_super_admin:
            from rest_framework.exceptions import PermissionDenied
            raise PermissionDenied("Only hosts have earnings to export.")

        from analytics.services import export_host_earnings_csv
        csv_data = export_host_earnings_csv(request.user)
        response = HttpResponse(csv_data, content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="nexivo-earnings.csv"'
        return response
