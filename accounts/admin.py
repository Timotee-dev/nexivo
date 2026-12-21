from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin

from accounts.models import AuditLog, CustomerProfile, HostProfile, User


@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    ordering = ["-created_at"]
    list_display = ["email", "username", "role", "status", "is_staff", "created_at"]
    list_filter = ["role", "status", "is_staff", "email_verified"]
    search_fields = ["email", "username", "phone_number", "first_name", "last_name"]
    readonly_fields = ["id", "created_at", "updated_at", "last_login_ip"]

    fieldsets = (
        (None, {"fields": ("email", "username", "password")}),
        ("Personal info", {"fields": ("first_name", "last_name", "phone_number", "avatar", "bio", "date_of_birth")}),
        ("Role & Status", {"fields": ("role", "status")}),
        ("Verification", {"fields": ("email_verified", "phone_verified")}),
        ("Permissions", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Security", {"fields": ("last_login_ip", "failed_login_attempts", "locked_until")}),
        ("Important dates", {"fields": ("last_login", "created_at", "updated_at")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("email", "username", "role", "password1", "password2")}),
    )


@admin.register(HostProfile)
class HostProfileAdmin(admin.ModelAdmin):
    list_display = [
        "user", "business_name",
        "bank_details_verified", "can_sell_paid_tickets", "total_revenue",
    ]
    list_filter = ["bank_details_verified", "can_sell_paid_tickets"]
    search_fields = ["user__email", "business_name"]
    readonly_fields = [
        "id", "total_events_created", "total_tickets_sold",
        "total_revenue", "average_rating", "created_at", "updated_at",
    ]
    actions = ["retry_paystack_subaccount"]

    @admin.action(description="🏦 Create / retry payout subaccount (shows the gateway's answer)")
    def retry_paystack_subaccount(self, request, queryset):
        from django.contrib import messages
        from payments.tasks import create_host_subaccounts
        for profile in queryset.select_related("user"):
            existing = profile.paystack_subaccount_code or profile.flutterwave_subaccount_id
            if existing:
                self.message_user(request, f"{profile.user.email}: already has {existing}.")
                continue
            outcome = create_host_subaccounts(profile.id) or {}
            if outcome.get("ok"):
                profile.refresh_from_db()
                self.message_user(request, f"{profile.user.email}: subaccount created "
                                           f"({profile.paystack_subaccount_code or profile.flutterwave_subaccount_id}). "
                                           f"Paid tickets enabled.")
            else:
                self.message_user(request, f"{profile.user.email}: gateway said — "
                                           f"{outcome.get('error') or 'missing bank details'}", level=messages.ERROR)



@admin.register(CustomerProfile)
class CustomerProfileAdmin(admin.ModelAdmin):
    list_display = ["user", "city", "country"]
    search_fields = ["user__email", "city"]


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ["action", "actor", "target_model", "target_id", "created_at"]
    list_filter = ["action", "target_model"]
    search_fields = ["actor__email", "target_id"]
    readonly_fields = [f.name for f in AuditLog._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser
