"""Account, consent, profile and deletion-audit models (§16.5, §16.9).

Identity rules that are easy to get wrong and are therefore enforced in one
place, `normalise_email` / `email_throttle_key`:

* registration storage + uniqueness = lowercase, then NFC (C-433, not NFKC);
* throttle keying = lowercase only, all other code points untouched (C-432);
* login lookup is case-insensitive (C-264) and uses the same normalisation.

A rating of 0 must never be confused with a missing rating, and a missing
display name must never be confused with an empty one; both are handled with
explicit NULL semantics.
"""

from __future__ import annotations

import unicodedata
import uuid

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

ROLE_USER = "user"
ROLE_MODERATOR = "moderator"
ROLE_OPERATOR = "operator"
ROLE_ADMIN = "admin"

ROLE_CHOICES = (
    (ROLE_USER, "کاربر"),
    (ROLE_MODERATOR, "ناظر"),
    (ROLE_OPERATOR, "اپراتور"),
    (ROLE_ADMIN, "مدیر"),
)

#: Roles allowed to reach the management API (§16.9 C-497).
MANAGEMENT_ROLES = frozenset({ROLE_MODERATOR, ROLE_OPERATOR, ROLE_ADMIN})


def normalise_email(raw: str) -> str:
    """Storage/uniqueness form: lowercase then NFC (C-433)."""
    return unicodedata.normalize("NFC", raw.strip().lower())


def email_throttle_key(raw: str) -> str:
    """Throttle key: lowercase only, no Unicode normalisation (C-432)."""
    return raw.strip().lower()


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email: str, password: str | None = None, **extra):
        if not email:
            raise ValueError("email is required")
        email = normalise_email(email)
        user = self.model(email=email, **extra)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str | None = None, **extra):
        extra.setdefault("role", ROLE_ADMIN)
        extra.setdefault("is_staff", True)
        extra.setdefault("is_superuser", True)
        return self.create_user(email, password, **extra)


class User(AbstractBaseUser, PermissionsMixin):
    """First-party account. The same UUID is the Neo4j `:User.id` (C-103)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    email = models.EmailField("ایمیل", max_length=254, unique=True)
    display_name = models.CharField(
        "نام نمایشی", max_length=80, null=True, blank=True
    )
    age_years = models.PositiveSmallIntegerField(
        "سن",
        null=True,
        blank=True,
        validators=[MinValueValidator(13), MaxValueValidator(120)],
        help_text="سن کامل به سال؛ فقط برای توصیه‌ی مناسب. اختیاری.",
    )
    role = models.CharField("نقش", max_length=16, choices=ROLE_CHOICES, default=ROLE_USER)

    personalization_opt_in = models.BooleanField("رضایت شخصی‌سازی", default=False)
    personalization_consent_at = models.DateTimeField("زمان رضایت", null=True, blank=True)

    is_active = models.BooleanField("فعال", default=True)
    is_staff = models.BooleanField("دسترسی ادمین جنگو", default=False)
    date_joined = models.DateTimeField("تاریخ عضویت", auto_now_add=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS: list[str] = []

    class Meta:
        db_table = "accounts_user"
        verbose_name = "حساب"
        verbose_name_plural = "حساب‌ها"
        indexes = [models.Index(fields=["role"])]

    def __str__(self) -> str:  # pragma: no cover - admin convenience
        return self.email

    # -- identity helpers ---------------------------------------------------
    def save(self, *args, **kwargs):
        if self.email:
            self.email = normalise_email(self.email)
        super().save(*args, **kwargs)

    @property
    def is_management(self) -> bool:
        return self.role in MANAGEMENT_ROLES

    @property
    def is_application_admin(self) -> bool:
        return self.role == ROLE_ADMIN

    def can_personalise(self) -> bool:
        """Recommendations, events and ratings require login **and** opt-in."""
        return bool(self.is_active and self.personalization_opt_in)

    # -- display helpers ----------------------------------------------------
    @property
    def public_display_name(self) -> str:
        """Comment attribution: stored name, else the approved fallback (C-231)."""
        if self.display_name and self.display_name.strip():
            return self.display_name
        return "کاربر"

    @property
    def short_id(self) -> str:
        """Abbreviated UUID for list rows: 8 hex + … + 4 hex (C-255–C-258)."""
        raw = self.id.hex
        return f"{raw[:8]}…{raw[-4:]}"


class ProfilePhoto(models.Model):
    """Owner-only photo (C-196–C-201).

    Deliberately a `FileField`, not an `ImageField`: C-198 forbids adding
    Pillow or decoding the image at all. Integrity comes from the recorded
    `sha256`, `bytes`, and `content_type`, all computed from the validated
    upload, and from serving the bytes with `nosniff` under a strict CSP.
    """

    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name="photo", verbose_name="کاربر"
    )
    path = models.CharField("مسیر نسبت به مخزن عکس", max_length=300)
    sha256 = models.CharField("اثر انگشت", max_length=64)
    bytes = models.PositiveIntegerField("حجم", default=0)
    content_type = models.CharField("نوع محتوا", max_length=32)
    created_at_utc = models.DateTimeField("زمان بارگذاری", auto_now_add=True)

    class Meta:
        db_table = "accounts_photo"
        verbose_name = "عکس پروفایل"
        verbose_name_plural = "عکس‌های پروفایل"

    def __str__(self) -> str:  # pragma: no cover
        return f"photo:{self.user_id}"

    @property
    def absolute_path(self):
        from django.conf import settings
        from pathlib import Path

        return Path(settings.MEDIA_ROOT) / self.path


class AccountDeletionAudit(models.Model):
    """Proof that a deletion happened, with the mode only — never the identity.

    The pseudonym is a fresh random key; it cannot be derived from the old
    account id or email (C-381).
    """

    class Mode(models.TextChoices):
        ANONYMISED = "anonymised", "حفظ تاریخچه با کلید تصادفی"
        PURGED = "purged", "حذف کامل"

    subject_ref = models.CharField("کلید تصادفی", max_length=32, db_index=True)
    mode = models.CharField("حالت", max_length=16, choices=Mode.choices)
    requested_at = models.DateTimeField("زمان درخواست", auto_now_add=True)
    completed_at = models.DateTimeField("زمان انجام", null=True, blank=True)

    class Meta:
        db_table = "accounts_deletion_audit"
        verbose_name = "سابقه‌ی حذف حساب"
        verbose_name_plural = "سوابق حذف حساب"

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.mode}:{self.subject_ref}"
