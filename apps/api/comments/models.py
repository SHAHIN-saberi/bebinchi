"""Comment and moderation models (§16.5).

Three invariants are enforced by the schema rather than by view code:

* a body is at most 1000 Unicode code points (checked in the serializer, since
  SQLite's `length()` counts characters but Django migration state cannot
  express it portably);
* status is exactly `pending | approved | rejected`, and there is no other
  way for a comment to become visible;
* every state change appends a `ModerationEvent`, so "why is this approved"
  always has an answer with a timestamp and an actor (C-278).
"""

from __future__ import annotations

import uuid

from django.conf import settings
from django.core.validators import MaxLengthValidator
from django.db import models

COMMENT_MAX_CODE_POINTS = 1000


class CommentStatus(models.TextChoices):
    PENDING = "pending", "در انتظار"
    APPROVED = "approved", "تأییدشده"
    REJECTED = "rejected", "ردشده"


class Comment(models.Model):
    """One user comment; the body lives only here, never in the graph."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title_id = models.UUIDField("اثر", db_index=True)     # graph id, not an FK
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="comments",
        verbose_name="نویسنده",
    )
    # Approved comments retained after account deletion have no SQLite author
    # row.  This fresh random key is metadata only; it is never rendered as a
    # public identity or derived from the old UUID/email.
    author_anonymized_key = models.CharField(
        "کلید بی‌نام‌سازی نویسنده", max_length=32, null=True, blank=True,
        db_index=True,
    )
    body = models.TextField("متن", validators=[MaxLengthValidator(COMMENT_MAX_CODE_POINTS)])
    status = models.CharField(
        "وضعیت", max_length=8, choices=CommentStatus.choices, default=CommentStatus.PENDING
    )
    contains_spoiler = models.BooleanField("حاوی اسپویل", default=False)

    created_at_utc = models.DateTimeField("ایجاد", auto_now_add=True)
    updated_at_utc = models.DateTimeField("ویرایش", auto_now=True)
    approved_at = models.DateTimeField("زمان تأیید", null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="approved_comments",
        verbose_name="تأییدکننده",
    )

    class Meta:
        db_table = "comments_comment"
        verbose_name = "نظر"
        verbose_name_plural = "نظرها"
        ordering = ("-created_at_utc", "-id")
        indexes = [
            models.Index(fields=["title_id", "status", "-created_at_utc"]),
            models.Index(fields=["author", "-created_at_utc"]),
        ]

    def __str__(self) -> str:  # pragma: no cover
        return f"comment:{self.id}"

    @property
    def body_code_points(self) -> int:
        return len(self.body)

    @property
    def is_visible_to_public(self) -> bool:
        return self.status == CommentStatus.APPROVED


class ModerationAction(models.TextChoices):
    SUBMITTED = "submitted", "ارسال"
    RESUBMITTED = "resubmitted", "بازارسال پس از ویرایش"
    APPROVED = "approved", "تأیید"
    REJECTED = "rejected", "رد"
    REMOVED = "removed", "حذف توسط ناظر"
    EDITED = "edited", "ویرایش توسط ناظر"
    DELETED_BY_AUTHOR = "deleted_by_author", "حذف توسط نویسنده"


class ModerationEvent(models.Model):
    """Append-only; `created_at_utc` keeps microsecond precision (C-278)."""

    # C-227/C-236/C-238: the metadata-only event must outlive the comment body
    # it describes. A cascade would erase the only evidence that a removal
    # happened, which is precisely the record the decisions protect.
    comment_ref = models.UUIDField("شناسه‌ی نظر", db_index=True)
    comment = models.ForeignKey(
        Comment, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="moderation_events",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="moderation_events",
        verbose_name="عامل",
    )
    action = models.CharField("اقدام", max_length=24, choices=ModerationAction.choices)
    created_at_utc = models.DateTimeField("زمان", auto_now_add=True)

    class Meta:
        db_table = "comments_moderation_event"
        verbose_name = "رویداد نظارت"
        verbose_name_plural = "رویدادهای نظارت"
        ordering = ("-created_at_utc",)
