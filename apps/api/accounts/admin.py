"""Django admin registration for accounts (management panel fallback)."""

from django.contrib import admin

from .models import AccountDeletionAudit, ProfilePhoto, User


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ("email", "display_name", "role", "personalization_opt_in", "is_active")
    list_filter = ("role", "personalization_opt_in", "is_active")
    search_fields = ("email", "display_name")
    readonly_fields = ("id", "date_joined", "last_login")


@admin.register(ProfilePhoto)
class ProfilePhotoAdmin(admin.ModelAdmin):
    list_display = ("user", "created_at_utc", "bytes", "content_type")


@admin.register(AccountDeletionAudit)
class AccountDeletionAuditAdmin(admin.ModelAdmin):
    list_display = ("subject_ref", "mode", "requested_at", "completed_at")
    readonly_fields = ("subject_ref", "mode", "requested_at", "completed_at")
