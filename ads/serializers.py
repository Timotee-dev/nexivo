from rest_framework import serializers

from .models import AdCampaign


class AdCampaignCreateSerializer(serializers.ModelSerializer):
    """
    What a business submits. Price, status, reference and every date are set
    by the server — an advertiser cannot name their own price or publish
    themselves by posting a status.
    """

    class Meta:
        model = AdCampaign
        fields = [
            "id", "business_name", "contact_email", "contact_phone",
            "image", "headline", "body", "target_url",
            "placement", "days", "amount", "status",
        ]
        read_only_fields = ["id", "amount", "status"]

    def validate_days(self, value):
        if value < 1:
            raise serializers.ValidationError("Choose at least one day.")
        if value > 90:
            raise serializers.ValidationError("The longest booking is 90 days.")
        return value

    def validate_image(self, value):
        if value.size > 5 * 1024 * 1024:
            raise serializers.ValidationError("Image must be 5MB or smaller.")
        return value


class AdCampaignPublicSerializer(serializers.ModelSerializer):
    """What a visitor is allowed to see. No contact details, no price."""

    class Meta:
        model = AdCampaign
        fields = ["id", "business_name", "headline", "body", "image", "target_url"]


class AdCampaignOwnerSerializer(serializers.ModelSerializer):
    """What the advertiser sees about their own booking."""

    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = AdCampaign
        fields = [
            "id", "business_name", "headline", "body", "image", "target_url",
            "placement", "days", "amount", "status", "status_display",
            "starts_at", "ends_at", "impressions", "clicks",
            "rejection_reason", "created_at",
        ]
        read_only_fields = fields
