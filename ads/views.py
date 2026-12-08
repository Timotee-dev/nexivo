import logging
import uuid

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from payments.gateways.registry import get_gateway_client

from .models import AdCampaign
from .serializers import (
    AdCampaignCreateSerializer,
    AdCampaignOwnerSerializer,
    AdCampaignPublicSerializer,
)

logger = logging.getLogger(__name__)


def _new_reference() -> str:
    return f"ADV-{uuid.uuid4().hex[:10].upper()}"


class AdCampaignCreateView(generics.CreateAPIView):
    """
    A business submits an advert. The price is worked out here, never taken
    from the request, and the advert starts life unpaid and unpublished.
    """

    serializer_class = AdCampaignCreateSerializer
    permission_classes = [AllowAny]

    def perform_create(self, serializer):
        days = serializer.validated_data["days"]
        serializer.save(
            advertiser=self.request.user if self.request.user.is_authenticated else None,
            amount=AdCampaign.price_for(days),
            status=AdCampaign.Status.PENDING_PAYMENT,
            payment_reference=_new_reference(),
        )


class AdCampaignPayView(APIView):
    """Starts a hosted Paystack checkout for an unpaid advert."""

    permission_classes = [AllowAny]

    def post(self, request, pk):
        try:
            campaign = AdCampaign.objects.get(pk=pk)
        except AdCampaign.DoesNotExist:
            return Response({"detail": "Not found."}, status=404)

        if campaign.status != AdCampaign.Status.PENDING_PAYMENT:
            return Response(
                {"detail": "This advert has already been paid for."}, status=400
            )

        client = get_gateway_client("paystack")
        result = client.initialize_transaction(
            reference=campaign.payment_reference,
            amount=campaign.amount,
            currency="NGN",
            email=campaign.contact_email,
            callback_url=f"{settings.FRONTEND_URL}/advertise/callback/",
            metadata={"kind": "ad_campaign", "campaign_id": str(campaign.id)},
        )
        return Response({
            "checkout_url": result["checkout_url"],
            "reference": campaign.payment_reference,
            "amount": str(campaign.amount),
        })


class AdCampaignVerifyView(APIView):
    """
    Confirms payment by asking Paystack directly. Landing back on the site is
    not proof of anything, so the redirect only tells us which reference to
    go and check.
    """

    permission_classes = [AllowAny]

    def get(self, request):
        reference = request.query_params.get("reference", "").strip()
        if not reference:
            return Response({"detail": "Missing reference."}, status=400)

        with transaction.atomic():
            try:
                campaign = AdCampaign.objects.select_for_update().get(
                    payment_reference=reference
                )
            except AdCampaign.DoesNotExist:
                return Response({"detail": "Unknown reference."}, status=404)

            if campaign.status != AdCampaign.Status.PENDING_PAYMENT:
                return Response({
                    "status": campaign.status,
                    "detail": "Payment already confirmed. Your advert is being reviewed.",
                })

            client = get_gateway_client("paystack")
            result = client.verify_transaction(reference=reference)

            if result["status"] != "success":
                return Response({"status": "pending", "detail": "Payment not confirmed yet."})

            # Underpayment must not buy an advert.
            if result["amount"] < campaign.amount:
                logger.warning(
                    "Ad %s underpaid: expected %s got %s",
                    campaign.id, campaign.amount, result["amount"],
                )
                return Response(
                    {"status": "underpaid", "detail": "The amount paid is short."},
                    status=400,
                )

            campaign.mark_paid()

        return Response({
            "status": campaign.status,
            "detail": "Payment confirmed. Your advert goes live once we have checked it.",
        })


class LiveAdsView(generics.ListAPIView):
    """Approved adverts inside their run window, for the public site."""

    serializer_class = AdCampaignPublicSerializer
    permission_classes = [AllowAny]
    pagination_class = None

    def get_queryset(self):
        now = timezone.now()
        qs = AdCampaign.objects.filter(
            status=AdCampaign.Status.APPROVED,
            starts_at__lte=now,
            ends_at__gt=now,
        )
        placement = self.request.query_params.get("placement")
        if placement in (AdCampaign.Placement.HOME, AdCampaign.Placement.EVENTS):
            qs = qs.filter(placement__in=[placement, AdCampaign.Placement.BOTH])
        return qs.order_by("?")[:6]


class AdClickView(APIView):
    """Counts a click and hands back where to send the visitor."""

    permission_classes = [AllowAny]

    def post(self, request, pk):
        try:
            campaign = AdCampaign.objects.get(pk=pk)
        except AdCampaign.DoesNotExist:
            return Response({"detail": "Not found."}, status=404)
        AdCampaign.objects.filter(pk=pk).update(clicks=F("clicks") + 1)
        return Response({"target_url": campaign.target_url})


class MyAdsView(generics.ListAPIView):
    """An advertiser's own bookings."""

    serializer_class = AdCampaignOwnerSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_queryset(self):
        return AdCampaign.objects.filter(advertiser=self.request.user)


class AdStatusView(generics.RetrieveAPIView):
    """
    Lets someone who just paid see where their advert stands, by id. It
    exposes no contact details and no other advertiser's data.
    """

    serializer_class = AdCampaignOwnerSerializer
    permission_classes = [AllowAny]
    queryset = AdCampaign.objects.all()
