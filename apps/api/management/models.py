"""Management records (§16.5).

Two tables, both **append-only**:

* `ManagementAudit` — every privileged action, with an actor, an action verb,
  a target reference, and a timestamp. It never stores the previous or new
  value of a field except display name, which has its own metadata-only
  audit in `accounts`.
* `ArchiveAudit` — exactly four business fields per C-439: actor, operation,
  result, timestamp. Anything richer would be a second, unapproved record.

Retention is 90 days with automatic deletion (C-439), implemented by
`purge_audit()` rather than a cron: the purge runs on write and on the
management dashboard's own read path, so no external scheduler is required.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone

AUDIT_RETENTION_DAYS = 90


class ManagementAudit(models.Model):
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="management_actions",
        verbose_name="عامل",
    )
    action = models.CharField("اقدام", max_length=48, db_index=True)
    target_ref = models.CharField("هدف", max_length=64, db_index=True)
    created_at_utc = models.DateTimeField("زمان", auto_now_add=True, db_index=True)

    class Meta:
        db_table = "management_audit"
        verbose_name = "رویداد مدیریت"
        verbose_name_plural = "رویدادهای مدیریت"
        ordering = ("-created_at_utc",)
        indexes = [models.Index(fields=["actor", "-created_at_utc"])]

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.action}:{self.target_ref}"


class ArchiveAudit(models.Model):
    """Exactly four business fields (C-439): actor, operation, result, time."""

    class Operation(models.TextChoices):
        EXPORT = "export", "صدور"
        RESTORE = "restore", "بازگردانی"

    class Result(models.TextChoices):
        SUCCESS = "success", "موفق"
        REJECTED = "rejected", "ردشده"
        FAILED = "failed", "ناموفق"

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name="archive_actions",
        verbose_name="عامل",
    )
    operation = models.CharField("عملیات", max_length=8, choices=Operation.choices)
    result = models.CharField("نتیجه", max_length=8, choices=Result.choices)
    created_at_utc = models.DateTimeField("زمان", auto_now_add=True, db_index=True)

    class Meta:
        db_table = "management_archive_audit"
        verbose_name = "رویداد بایگانی"
        verbose_name_plural = "رویدادهای بایگانی"
        ordering = ("-created_at_utc",)


def purge_audit(now=None) -> int:
    """Delete audit rows older than the approved 90-day retention (C-439)."""
    from datetime import timedelta

    cutoff = (now or timezone.now()) - timedelta(days=AUDIT_RETENTION_DAYS)
    deleted = 0
    for model in (ManagementAudit, ArchiveAudit):
        count, _ = model.objects.filter(created_at_utc__lt=cutoff).delete()
        deleted += count
    return deleted


class AuditAction(models.TextChoices):
    """The closed set of audited actions; a new verb needs a decision."""

    # The exact string C-498 specifies for a display-name edit.
    DISPLAY_NAME_EDIT = "display_name_edit", "تغییر نام نمایشی"
    ACCOUNT_VIEWED = "account.viewed", "مشاهده‌ی حساب"
    PHOTO_VIEWED = "account.photo_viewed", "مشاهده‌ی عکس"
    PHOTO_DELETED = "account.photo_deleted", "حذف عکس"
    COMMENT_APPROVED = "comment.approved", "تأیید نظر"
    COMMENT_REJECTED = "comment.rejected", "رد نظر"
    COMMENT_BODY_EDITED = "comment.body_edited", "ویرایش متن نظر"
    ARCHIVE_REQUESTED = "archive.requested", "درخواست بایگانی"


def anonymise_actor_rows(user_id, placeholder: str) -> int:
    """Replace a deleted account's audit identity with the placeholder (C-498).

    C-282 requires this only after the C-175/C-176 gate passes; when it does
    not, the deletion routine deletes the rows instead. Audit rows never hold
    emails or name values, so replacing the actor reference is sufficient.
    """
    updated = ManagementAudit.objects.filter(actor_id=user_id).count()
    ManagementAudit.objects.filter(actor_id=user_id).update(actor=None,
                                                            target_ref=placeholder)
    updated += ArchiveAudit.objects.filter(actor_id=user_id).count()
    ArchiveAudit.objects.filter(actor_id=user_id).update(actor=None)
    return updated


def delete_actor_rows(user_id) -> int:
    """The fail-closed branch of C-282: remove the rows with the account."""
    deleted, _ = ManagementAudit.objects.filter(actor_id=user_id).delete()
    deleted += ArchiveAudit.objects.filter(actor_id=user_id).delete()[0]
    return deleted
