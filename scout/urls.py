from django.urls import path

from scout.views import LeadListView, LeadUpdateView, ScoutRunNowView, ScoutSummaryView

urlpatterns = [
    path("leads/", LeadListView.as_view(), name="scout_leads"),
    path("leads/<int:pk>/", LeadUpdateView.as_view(), name="scout_lead_update"),
    path("summary/", ScoutSummaryView.as_view(), name="scout_summary"),
    path("run/", ScoutRunNowView.as_view(), name="scout_run"),
]
