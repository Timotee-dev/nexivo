from django.urls import path

from autopilot.views import AssistantAskView, AssistantContactView

urlpatterns = [
    path("ask/", AssistantAskView.as_view(), name="assistant_ask"),
    path("contact/", AssistantContactView.as_view(), name="assistant_contact"),
]
