"""Comment payloads (§16.10, C-214/C-215, C-233).

Deliberate details:

* the server **trims nothing** (C-217) — what the user typed is what is
  stored — but it rejects a body that is empty *and* a body that is
  whitespace-only, tested with `str.isspace()` (C-215);
* length counts Unicode code points via `len(body)` (C-314/C-315 semantics);
* attribution uses the stored display name or the approved fallback
  «کاربر» (C-231), never the email and never a truncated UUID in public.
"""

from __future__ import annotations

from rest_framework import serializers

from .models import COMMENT_MAX_CODE_POINTS, Comment


class CommentAuthorSerializer(serializers.Serializer):
    display_name = serializers.CharField()


class CommentSerializer(serializers.ModelSerializer):
    author = serializers.SerializerMethodField()
    is_own = serializers.SerializerMethodField()

    class Meta:
        model = Comment
        fields = (
            "id", "title_id", "body", "contains_spoiler", "status",
            "created_at_utc", "updated_at_utc", "author", "is_own",
        )
        read_only_fields = fields

    def get_author(self, obj) -> dict:
        if obj.author is None:
            return {"display_name": "کاربر"}
        return {"display_name": obj.author.public_display_name}

    def get_is_own(self, obj) -> bool:
        request = self.context.get("request")
        return bool(request and request.user.is_authenticated
                    and obj.author_id is not None
                    and obj.author_id == request.user.id)


class CommentCreateSerializer(serializers.Serializer):
    body = serializers.CharField(allow_blank=True, trim_whitespace=False)
    contains_spoiler = serializers.BooleanField(default=False)

    def validate_body(self, value: str) -> str:
        if not value or value.isspace():
            raise serializers.ValidationError("متن نظر نمی‌تواند خالی باشد.")
        if len(value) > COMMENT_MAX_CODE_POINTS:
            raise serializers.ValidationError(
                f"متن نظر حداکثر {COMMENT_MAX_CODE_POINTS} نویسه است."
            )
        # C-217: no trimming, no silent rewrites.
        return value


class CommentEditSerializer(serializers.Serializer):
    body = serializers.CharField(allow_blank=True, trim_whitespace=False)
    contains_spoiler = serializers.BooleanField(required=False)

    def validate_body(self, value: str) -> str:
        if not value or value.isspace():
            raise serializers.ValidationError("متن نظر نمی‌تواند خالی باشد.")
        if len(value) > COMMENT_MAX_CODE_POINTS:
            raise serializers.ValidationError(
                f"متن نظر حداکثر {COMMENT_MAX_CODE_POINTS} نویسه است."
            )
        return value
