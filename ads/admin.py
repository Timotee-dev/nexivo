from django.contrib import admin, messages
from django.utils.html import format_html

from .models import AdCampaign


@admin.register(AdCampaign)
class AdCampaignAdmin(admin.ModelAdmin):
    """
    The approval queue. Nothing an advertiser submits reaches the public site
    until it is approved here, so paid adverts land in "Paid — awaiting
    review" and wait.
    """

    list_display = (
        "business_name", "headline", "status", "placement",
        "days", "amount", "paid_at", "ends_at", "impressions", "clicks",
    )
    list_filter = ("status", "placement", "created_at")
    search_fields = ("business_name", "headline", "contact_email", "payment_reference")
    readonly_fields = (
        "id", "payment_reference", "amount", "paid_at", "starts_at", "ends_at",
        "impressions", "clicks", "reviewed_by", "reviewed_at",
        "created_at", "updated_at", "preview",
    )
    actions = ("approve_selected", "reject_selected")

    def preview(self, obj):
        if not obj.image:
            return "—"
        return format_html(
            '<img src="{}" style="max-width:320px;border-radius:8px">', obj.image.url
        )
    preview.short_description = "Image preview"

    @admin.action(description="Approve — put live for the paid number of days")
    def approve_selected(self, request, queryset):
        done = 0
        for campaign in queryset:
            if campaign.status != AdCampaign.Status.PENDING_REVIEW:
                continue
            campaign.approve(by=request.user)
            done += 1
        skipped = queryset.count() - done
        self.message_user(
            request,
            f"Approved {done}." + (f" Skipped {skipped} not awaiting review." if skipped else ""),
            messages.SUCCESS if done else messages.WARNING,
        )

    @admin.action(description="Reject")
    def reject_selected(self, request, queryset):
        for campaign in queryset:
            campaign.reject(by=request.user, reason="Rejected by admin.")
        self.message_user(request, f"Rejected {queryset.count()}.", messages.SUCCESS)
