"""`python apps/api/manage.py bootstrap_admin` (C-395–C-402, C-499).

Contract, in order:

* the email arrives on **stdin** (C-398), never in argv, so it cannot leak
  through the process table or shell history;
* Django's standard email validator runs; an invalid address prints a clear
  terminal error and exits non-zero without creating anything (C-399);
* an already-registered email is refused **without changing** that account
  (C-400), also non-zero;
* any other operational failure aborts with a non-sensitive message, a
  non-zero exit, and no automatic retry (C-401);
* a rerun is refused when an application administrator already exists (C-402).

The password is read with `getpass` (no echo) when a TTY is attached, or from
stdin's second line when the wizard pipes both values, and it is never echoed,
logged, or written to `.env`.
"""

from __future__ import annotations

import getpass
import sys

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email

from apps.api.accounts.models import ROLE_ADMIN, User, normalise_email

EXIT_VALIDATION = 1
EXIT_OPERATIONAL = 2


class Command(BaseCommand):
    help = "Create the first application administrator from stdin (C-499)."

    def handle(self, *args, **options):
        email_raw = sys.stdin.readline().strip()
        if not email_raw:
            self.stderr.write("Initial administrator email: (nothing was piped in)")
            raise SystemExit(EXIT_VALIDATION)

        try:
            validate_email(email_raw)
        except ValidationError:
            self.stderr.write(f"ایمیل معتبر نیست: {email_raw}")
            raise SystemExit(EXIT_VALIDATION)

        email = normalise_email(email_raw)

        if User.objects.filter(role=ROLE_ADMIN).exists():
            self.stderr.write(
                "یک مدیر برنامه از قبل وجود دارد؛ ساخت دوباره مجاز نیست (C-402)."
            )
            raise SystemExit(EXIT_VALIDATION)

        if User.objects.filter(email=email).exists():
            self.stderr.write(
                "این ایمیل قبلاً ثبت شده است و تغییر نکرد؛ ایمیل دیگری وارد کنید (C-400)."
            )
            raise SystemExit(EXIT_VALIDATION)

        password = self._read_password()
        try:
            validate_password(password)
        except ValidationError as exc:
            for message in exc.messages:
                self.stderr.write(message)
            raise SystemExit(EXIT_VALIDATION)

        try:
            user = User.objects.create_user(
                email=email, password=password, role=ROLE_ADMIN,
                is_staff=True, is_superuser=True,
            )
        except Exception as exc:                       # pragma: no cover - ops
            # Never echo driver/detail text that could contain a credential.
            self.stderr.write("ساخت حساب مدیر ناموفق بود. گزارش بدون اطلاعات حساس:")
            self.stderr.write(type(exc).__name__)
            raise SystemExit(EXIT_OPERATIONAL)

        self.stdout.write(self.style.SUCCESS(f"مدیر ساخته شد: {user.email}"))

    def _read_password(self) -> str:
        """First line already consumed for the email; password is the second."""
        if sys.stdin.isatty():
            return getpass.getpass("Password: ")
        line = sys.stdin.readline().rstrip("\n")
        if not line:
            raise CommandError("رمز عبور از ورودی خوانده نشد.")
        return line
