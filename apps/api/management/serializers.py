"""Management payloads (§16.9, §16.10, C-252–C-313).

What a manager may and may not see is encoded in the field list, not in a
conditional in the view:

* **no email in list rows** (C-252) and no email anywhere in a list;
* display name, role, and the abbreviated UUID (C-255–C-258) in rows;
* exact age **only** inside account detail (C-403), never in a row;
* the photo is not a field at all — it is a byte stream on its own route, so
  no JSON payload can leak a path.

The display-name resource has its own tiny shapes because the Undo flow
depends on them byte-for-byte (C-303).
"""

from __future__ import annotations

from rest_framework import serializers

from apps.api.accounts.models import User
from apps.api.comments.models import Comment


class AccountRowSerializer(serializers.ModelSerializer):
    """List row. Deliberately has no `email` and no `age_years`."""

    short_id = serializers.CharField(read_only=True)
    display_name = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ("id", "short_id", "display_name", "role",
                  "personalization_opt_in", "is_active", "date_joined")
        read_only_fields = fields

    def get_display_name(self, obj) -> str | None:
        # `null` means unset; the public fallback «کاربر» is a comment
        # attribution rule and must not overwrite the stored state here.
        return obj.display_name


class AccountDetailSerializer(AccountRowSerializer):
    """Detail adds exact age (C-403) — and still no email, no photo path."""

    photo_present = serializers.SerializerMethodField()

    class Meta(AccountRowSerializer.Meta):
        fields = AccountRowSerializer.Meta.fields + ("age_years", "photo_present")
        read_only_fields = fields

    def get_photo_present(self, obj) -> bool:
        return hasattr(obj, "photo")


class DisplayNameSerializer(serializers.Serializer):
    """`{"display_name": "<value>"}` or `{"display_name": null}` (C-303)."""

    display_name = serializers.CharField(
        allow_null=True, allow_blank=True, trim_whitespace=False, max_length=None
    )

    def validate_display_name(self, value):
        if value is None:
            return None
        from django.conf import settings

        if len(value) > settings.DISPLAY_NAME_MAX_CODE_POINTS:
            raise serializers.ValidationError(
                f"نام نمایشی حداکثر {settings.DISPLAY_NAME_MAX_CODE_POINTS} نویسه است."
            )
        return value


class ModerationQueueRowSerializer(serializers.ModelSerializer):
    author_display_name = serializers.SerializerMethodField()
    title_id = serializers.UUIDField()

    class Meta:
        model = Comment
        fields = ("id", "title_id", "body", "contains_spoiler", "status",
                  "created_at_utc", "updated_at_utc", "author_display_name")
        read_only_fields = fields

    def get_author_display_name(self, obj) -> str:
        return obj.author.public_display_name if obj.author is not None else "کاربر"


class ModerationDecisionSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=("approve", "reject"))
    note = serializers.CharField(required=False, allow_blank=True, max_length=200)


class ModerationBodySerializer(serializers.Serializer):
    body = serializers.CharField(allow_blank=False, trim_whitespace=False)

    def validate_body(self, value: str) -> str:
        if value.isspace():
            raise serializers.ValidationError("متن نظر نمی‌تواند خالی باشد.")
        from apps.api.comments.models import COMMENT_MAX_CODE_POINTS

        if len(value) > COMMENT_MAX_CODE_POINTS:
            raise serializers.ValidationError(
                f"متن نظر حداکثر {COMMENT_MAX_CODE_POINTS} نویسه است."
            )
        return value


class AuditRowSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    actor_id = serializers.UUIDField(allow_null=True)
    action = serializers.CharField()
    target_ref = serializers.CharField()
    created_at_utc = serializers.DateTimeField()
