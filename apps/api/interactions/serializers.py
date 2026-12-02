"""Event and rating validation (§16.7, C-473–C-476).

Rejection is field-keyed and the batch is all-or-nothing. Rules implemented
here, each traceable to a decision:

* exactly the eight event types, no derived events;
* `SHOWN` and `SKIPPED` require `exposure_id`; `SHOWN` requires
  `list_position`; positions are zero-based;
* `created_at_utc` must be within 48 h of the server clock;
* `local_time` is `HH:MM` with `00 ≤ HH ≤ 23`;
* `utc_offset_minutes` is a multiple of 15 inside the real range;
* a rating is an integer 0–10 and `0` is a real value, never "missing".
"""

from __future__ import annotations

import re

from rest_framework import serializers

from .models import EVENT_WEIGHTS

LOCAL_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MAX_CLOCK_SKEW_HOURS = 48
OFFSET_RANGE = (-720, 840)              # UTC−12:00 … UTC+14:00


class EventItemSerializer(serializers.Serializer):
    event_type = serializers.ChoiceField(choices=sorted(EVENT_WEIGHTS))
    title_id = serializers.UUIDField()
    exposure_id = serializers.UUIDField(required=False, allow_null=True)
    list_position = serializers.IntegerField(required=False, allow_null=True, min_value=0)
    session_id = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, max_length=128
    )
    surface = serializers.ChoiceField(
        choices=("recommendations", "catalog"), required=False, allow_null=True
    )
    created_at_utc = serializers.DateTimeField()
    local_date = serializers.DateField()
    local_time = serializers.CharField()
    utc_offset_minutes = serializers.IntegerField()

    def validate_local_time(self, value: str) -> str:
        if not LOCAL_TIME_RE.match(value):
            raise serializers.ValidationError("زمان محلی باید به شکل HH:MM باشد.")
        return value

    def validate_utc_offset_minutes(self, value: int) -> int:
        low, high = OFFSET_RANGE
        if value % 15 != 0 or not (low <= value <= high):
            raise serializers.ValidationError(
                "اختلاف زمانی باید مضربی از ۱۵ دقیقه و در بازه‌ی مجاز باشد."
            )
        return value

    def validate_created_at_utc(self, value):
        from django.utils import timezone

        delta = abs((timezone.now() - value).total_seconds())
        if delta > MAX_CLOCK_SKEW_HOURS * 3600:
            raise serializers.ValidationError(
                "زمان رویداد بیش از ۴۸ ساعت با ساعت سرور اختلاف دارد."
            )
        return value

    def validate(self, attrs):
        event_type = attrs["event_type"]
        if event_type in ("SHOWN", "SKIPPED") and not attrs.get("exposure_id"):
            raise serializers.ValidationError(
                {"exposure_id": ["این رویداد به نمایش انتخاب‌شده مربوط نیست."]}
            )
        if event_type == "SHOWN" and attrs.get("list_position") is None:
            raise serializers.ValidationError(
                {"list_position": ["جای کارت در فهرست لازم است."]}
            )
        return attrs


class EventBatchSerializer(serializers.Serializer):
    """1–20 events, all-or-nothing (§16.10)."""

    events = EventItemSerializer(many=True)

    def validate_events(self, value):
        if not 1 <= len(value) <= 20:
            raise serializers.ValidationError("تعداد رویدادها باید بین ۱ و ۲۰ باشد.")
        return value


class RatingSerializer(serializers.Serializer):
    title_id = serializers.UUIDField()
    value = serializers.IntegerField(min_value=0, max_value=10)

    def validate_value(self, value: int) -> int:
        # IntegerField already rejects `5.5`; this keeps a string "7" valid,
        # and rejects a float that survived coercion.
        return int(value)


def flatten_item_errors(errors) -> dict:
    """Collapse `{"events": {"0": {"field": [...]}}}` to `{"field": [...]}`.

    §16.10 allows exactly two body shapes: `{"detail": ...}` and
    `{"field": [...]}`. DRF's ListSerializer nests per-item errors under an
    index, which is a third shape; since the batch is all-or-nothing and a
    client fixes items one at a time, the field keys are what a caller can act
    on. The first offending item wins, and its messages are merged so two
    problems in one item are both reported.
    """
    if not isinstance(errors, dict):
        return {"events": [str(errors)]}
    if "events" not in errors:
        return errors

    inner = errors["events"]
    if isinstance(inner, dict):
        for key in sorted(inner, key=lambda item: str(item)):
            item_errors = inner[key]
            if isinstance(item_errors, dict):
                return {
                    field: list(messages) if isinstance(messages, list) else [messages]
                    for field, messages in item_errors.items()
                }
            return {"events": [str(item_errors)]}
    if isinstance(inner, list) and inner:
        return {"events": [str(inner[0])]}
    return {"events": ["درخواست معتبر نیست."]}
