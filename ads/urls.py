from django.urls import path

from .views import (
    AdCampaignCreateView,
    AdCampaignPayView,
    AdCampaignVerifyView,
    AdClickView,
    AdStatusView,
    LiveAdsView,
    MyAdsView,
)

app_name = "ads"

urlpatterns = [
    path("", AdCampaignCreateView.as_view(), name="ad-create"),
    path("live/", LiveAdsView.as_view(), name="ad-live"),
    path("mine/", MyAdsView.as_view(), name="ad-mine"),
    path("verify/", AdCampaignVerifyView.as_view(), name="ad-verify"),
    path("<uuid:pk>/", AdStatusView.as_view(), name="ad-status"),
    path("<uuid:pk>/pay/", AdCampaignPayView.as_view(), name="ad-pay"),
    path("<uuid:pk>/click/", AdClickView.as_view(), name="ad-click"),
]
