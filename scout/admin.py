from django.contrib import admin

from scout.models import Lead, SearchRun


@admin.register(Lead)
class LeadAdmin(admin.ModelAdmin):
    list_display = ("created_at", "name", "email", "instagram", "city", "source", "score", "status")
    list_filter = ("status", "source", "country")
    search_fields = ("name", "email", "instagram", "city", "event_hint")
    readonly_fields = ("unsubscribe_token", "created_at", "updated_at", "emailed_at", "followed_up_at", "replied_at")


@admin.register(SearchRun)
class SearchRunAdmin(admin.ModelAdmin):
    list_display = ("ran_at", "query", "provider", "results", "new_leads")
    search_fields = ("query",)
