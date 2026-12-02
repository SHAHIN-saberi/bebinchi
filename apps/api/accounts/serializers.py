"""Account serializers (§16.9, §16.10).

Validation rules that come from approved decisions:

* display name: at most 80 Unicode code points, empty and whitespace-only are
  allowed and mean "not set" (C-314/C-315);
* age: whole years, 13–120, optional, owner-only;
* photo: JPEG/PNG only, signature + extension + declared type must agree,
  at most 2 MiB (C-196–C-198);
* email: stored lowercase + NFC (C-433).
"""

from __future__ import annotations

import unicodedata

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

from .models import ProfilePhoto, User, normalise_email

ALLOWED_PHOTO_TYPES = {"image/jpeg", "image/png"}
ALLOWED_PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png"}
MAGIC = {b"\xff\xd8\xff": "image/jpeg", b"\x89PNG\r\n\x1a\n": "image/png"}


def sniff_image_type(head: bytes) -> str | None:
    """Return the MIME type implied by the first bytes, or None."""
    for signature, mime in MAGIC.items():
        if head.startswith(signature):
            return mime
    return None


class UserSummarySerializer(serializers.ModelSerializer):
    """List-row representation: no email unless it is the caller's own row."""

    short_id = serializers.CharField(read_only=True)
    display_name = serializers.CharField(allow_null=True, read_only=True)

    class Meta:
        model = User
        fields = ("id", "short_id", "display_name", "role",
                  "personalization_opt_in", "date_joined")
        read_only_fields = fields


class UserSerializer(serializers.ModelSerializer):
    """The caller's own profile (GET/PATCH /api/auth/me/)."""

    display_name = serializers.CharField(
        allow_null=True, allow_blank=True, required=False, max_length=None,
        trim_whitespace=False,
    )
    age_years = serializers.IntegerField(
        allow_null=True, required=False, min_value=13, max_value=120
    )

    class Meta:
        model = User
        fields = (
            "id", "email", "display_name", "age_years", "role",
            "personalization_opt_in", "personalization_consent_at",
            "date_joined", "last_login",
        )
        read_only_fields = (
            "id", "email", "role", "personalization_opt_in",
            "personalization_consent_at", "date_joined", "last_login",
        )

    def validate_display_name(self, value):
        if value is None:
            return None
        # Count Unicode code points, not grapheme clusters (C-315).
        if len(value) > settings.DISPLAY_NAME_MAX_CODE_POINTS:
            raise serializers.ValidationError(
                f"نام نمایشی حداکثر {settings.DISPLAY_NAME_MAX_CODE_POINTS} نویسه است."
            )
        return value


class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    display_name = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, max_length=None
    )
    age_years = serializers.IntegerField(required=False, allow_null=True,
                                         min_value=13, max_value=120)
    personalization_opt_in = serializers.BooleanField(required=True)

    def validate_email(self, value):
        email = normalise_email(value)
        if User.objects.filter(email=email).exists():
            raise serializers.ValidationError("این ایمیل قبلاً ثبت شده است.")
        return email

    def validate_password(self, value):
        validate_password(value)
        return value

    def validate_display_name(self, value):
        if value in (None, ""):
            return None
        if len(value) > settings.DISPLAY_NAME_MAX_CODE_POINTS:
            raise serializers.ValidationError(
                f"نام نمایشی حداکثر {settings.DISPLAY_NAME_MAX_CODE_POINTS} نویسه است."
            )
        return unicodedata.normalize("NFC", value)

    def create(self, validated_data):
        from django.utils import timezone

        opt_in = validated_data.pop("personalization_opt_in")
        password = validated_data.pop("password")
        user = User.objects.create_user(password=password, **validated_data)
        user.personalization_opt_in = opt_in
        user.personalization_consent_at = timezone.now() if opt_in else None
        user.save(update_fields=["personalization_opt_in", "personalization_consent_at"])
        return user


class LoginSerializer(serializers.Serializer):
    email = serializers.CharField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class PhotoSerializer(serializers.ModelSerializer):
    size = serializers.IntegerField(source="bytes")
    content_type = serializers.CharField()

    class Meta:
        model = ProfilePhoto
        fields = ("bytes", "sha256", "content_type", "created_at_utc", "size")
        read_only_fields = fields
