from django.contrib import admin

from autopilot.models import AutopilotLog, SupportConversation


@admin.register(SupportConversation)
class SupportConversationAdmin(admin.ModelAdmin):
    list_display = ("created_at", "channel", "email", "intent", "confidence", "escalated", "short")
    list_filter = ("escalated", "channel", "intent")
    search_fields = ("email", "message", "answer")
    readonly_fields = [f.name for f in SupportConversation._meta.fields]

    @admin.display(description="Message")
    def short(self, obj):
        return obj.message[:80]

    def has_add_permission(self, request):
        return False


@admin.register(AutopilotLog)
class AutopilotLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "kind", "key", "detail")
    list_filter = ("kind",)
    search_fields = ("key", "detail")
    readonly_fields = ("kind", "key", "detail", "created_at")

    def has_add_permission(self, request):
        return False
