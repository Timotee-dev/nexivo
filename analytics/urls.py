from django.urls import path
from analytics.views import (
    EventAnalyticsView, ExportBookingsCSVView, ExportHostEarningsCSVView,
    HostDashboardView, PlatformDashboardView, NexoraDashboardView,
)

app_name = "analytics"

urlpatterns = [
    path("host/", HostDashboardView.as_view(), name="host_dashboard"),
    path("host/export/csv/", ExportHostEarningsCSVView.as_view(), name="export_host_earnings"),
    path("platform/", PlatformDashboardView.as_view(), name="platform_dashboard"),
    path("nexora/", NexoraDashboardView.as_view(), name="nexora_dashboard"),
    path("event/<uuid:event_id>/", EventAnalyticsView.as_view(), name="event_analytics"),
    path("event/<uuid:event_id>/export/csv/", ExportBookingsCSVView.as_view(), name="export_csv"),
]
