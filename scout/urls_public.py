from django.urls import path

from scout.views import organisers_page, unsubscribe

urlpatterns = [
    path("scout/u/<str:token>/", unsubscribe, name="scout_unsubscribe"),
    path("nexora/organisers/", organisers_page, name="nexora_organisers"),
]
