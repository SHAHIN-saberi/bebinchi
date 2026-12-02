"""Permission classes derived from the single role matrix (§16.9 C-497).

Default deny. A view either asks "is the caller the owner of this object" or
"is the caller in a management role"; every other combination is refused.
"""

from rest_framework.permissions import BasePermission

from .models import MANAGEMENT_ROLES, ROLE_ADMIN, ROLE_MODERATOR, ROLE_OPERATOR

ACTION_VIEW_ALL_AUDIT = "audit.view_all"


class IsAuthenticatedOptIn(BasePermission):
    """Login **and** personalization consent (C-137/C-138)."""

    message = "برای این کار باید وارد شوی و رضایت شخصی‌سازی داده باشی."

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.can_personalise())


class IsManagementRole(BasePermission):
    """Any of admin / operator / moderator (C-497)."""

    message = "اجازه‌ی این کار را ندارید."

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.role in MANAGEMENT_ROLES)


class IsApplicationAdmin(BasePermission):
    """Archive create/download, restore, purge (C-436/C-439)."""

    message = "این کار فقط برای مدیر برنامه مجاز است."

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.role == ROLE_ADMIN)


class IsOwner(BasePermission):
    """Object-level ownership, used by profile and photo routes."""

    def has_object_permission(self, request, view, obj):
        owner_id = getattr(obj, "user_id", getattr(obj, "id", None))
        return bool(request.user.is_authenticated and owner_id == request.user.id)


def can_view_full_audit(user) -> bool:
    """Operators and admins see every audit event; moderators only their own."""
    return bool(user.is_authenticated and user.role in {ROLE_ADMIN, ROLE_OPERATOR})


def can_moderate(user) -> bool:
    return bool(user.is_authenticated and user.role in {ROLE_ADMIN, ROLE_OPERATOR, ROLE_MODERATOR})
