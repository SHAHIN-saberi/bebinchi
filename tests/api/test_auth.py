"""Auth contract tests (§16.10, C-263–C-315, C-394–C-433).

Each test names the decision it pins, so a future change that breaks a
decision fails a test whose docstring says which one.
"""

from __future__ import annotations

import unicodedata
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from apps.api.accounts.models import AccountDeletionAudit, ProfilePhoto, User
from apps.api.accounts.throttles import THROTTLE_BLOCK_SECONDS

PASSWORD = "correct-horse-battery-9"


@pytest.fixture(autouse=True)
def _clear_throttles():
    cache.clear()
    yield
    cache.clear()


def register(api, email="User@Example.com", password=PASSWORD, **extra):
    payload = {
        "email": email,
        "password": password,
        "personalization_opt_in": True,
        **extra,
    }
    return api.post(reverse("auth:register"), payload)


@pytest.fixture
def opted_in(db, api):
    response = register(api)
    assert response.status_code == 201, response.content
    return api, User.objects.get(email="user@example.com")


# ---------------------------------------------------------------------------
# Registration and identity
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_registration_lowercases_the_whole_address(api):
    """C-263: the full address is lowercased before storage."""
    assert register(api, email="MiXeD.Case+tag@Example.COM").status_code == 201
    assert User.objects.get().email == "mixed.case+tag@example.com"


@pytest.mark.django_db
def test_storage_is_nfc_even_when_the_input_is_not_normalised(client):
    """C-433: NFC is applied after lowercasing, and never NFKC.

    EmailValidator itself is ASCII-only, so the reachable case is an input
    that arrives decomposed; the manager must still store one canonical form
    and treat a second decomposition as the same address.
    """
    from apps.api.accounts.models import normalise_email

    decomposed = unicodedata.normalize("NFD", "JOSÉ@EXAMPLE.COM")
    normalised = normalise_email(decomposed)
    assert unicodedata.is_normalized("NFC", normalised)
    assert normalised == normalise_email(unicodedata.normalize("NFC", decomposed))


@pytest.mark.django_db
def test_normalisation_is_nfc_and_not_nfkc():
    """C-433 explicitly rejects NFKC: it would rewrite distinct characters."""
    from apps.api.accounts.models import normalise_email

    # U+FF21 FULLWIDTH LATIN CAPITAL LETTER A: NFKC folds it to "A", NFC keeps it.
    fullwidth = "\uff21li@example.com"
    assert normalise_email(fullwidth) != "ali@example.com"
    assert normalise_email(fullwidth).startswith("\uff41")


@pytest.mark.django_db
def test_duplicate_email_is_rejected_with_the_approved_sentence(api):
    assert register(api, email="dup@example.com").status_code == 201
    duplicate = register(api, email="DUP@example.com")
    assert duplicate.status_code == 400
    assert duplicate.json() == {"email": ["این ایمیل قبلاً ثبت شده است."]}


# ---------------------------------------------------------------------------
# Login, generic failure, logout
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_login_failure_is_identical_for_unknown_email_and_bad_password(api, opted_in):
    _, user = opted_in
    api.post(reverse("auth:logout"))

    unknown = api.post(
        reverse("auth:login"),
        {"email": "nobody@example.com", "password": PASSWORD},
            )
    wrong = api.post(
        reverse("auth:login"),
        {"email": user.email, "password": "wrong-password-here"},
            )
    assert unknown.status_code == wrong.status_code == 400
    assert unknown.json() == wrong.json() == {"detail": "ایمیل یا رمز عبور درست نیست."}


@pytest.mark.django_db
def test_login_is_case_insensitive_on_email(api, opted_in):
    """C-264: the lookup lowercases, so the stored form is found either way."""
    api.post(reverse("auth:logout"))
    response = api.post(
        reverse("auth:login"),
        {"email": "USER@EXAMPLE.COM", "password": PASSWORD},
            )
    assert response.status_code == 200


@pytest.mark.django_db
def test_logout_returns_204_and_ends_the_session(api, opted_in):
    assert api.post(reverse("auth:logout")).status_code == 204
    assert api.get(reverse("auth:me")).status_code == 403


def test_registration_starts_the_absolute_session_window(api, opted_in):
    api, _ = opted_in
    assert api.inner.session.get("_bbchi_session_created_at")


def test_absolute_session_expiry_revokes_authentication(api, opted_in):
    api, _ = opted_in
    session = api.inner.session
    session["_bbchi_session_created_at"] = (
        timezone.now() - timedelta(days=31)
    ).isoformat()
    session.save()
    assert api.get(reverse("auth:me")).status_code == 403


# ---------------------------------------------------------------------------
# Throttles (C-394–C-432)
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_fifteen_failed_logins_block_for_fifteen_minutes(api, opted_in):
    api, user = opted_in
    api.post(reverse("auth:logout"))

    # The threshold is 15: the fifteenth failure starts the block, so the
    # sixteenth request is the first one refused (C-394/C-405).
    for _ in range(15):
        assert api.post(
            reverse("auth:login"),
            {"email": user.email, "password": "wrong-password-here"},
        ).status_code == 400

    blocked = api.post(
        reverse("auth:login"),
        {"email": user.email, "password": "wrong-password-here"},
    )
    assert blocked.status_code == 429
    assert blocked.json() == {
        "detail": "درخواست شما موقتاً محدود شده است. لطفاً بعد از پایان زمان انتظار دوباره تلاش کنید."
    }
    retry_after = int(blocked["Retry-After"])
    # C-416: whole seconds rounded **up**, so a block set one instant ago
    # reports 901 for a 900-second window and never under-reports.
    assert 0 < retry_after <= THROTTLE_BLOCK_SECONDS + 1
    assert blocked["X-RateLimit-Remaining"] == "0"
    assert blocked["X-RateLimit-Limit"] == "15"
    assert int(blocked["X-RateLimit-Reset"]) >= int(timezone.now().timestamp())


@pytest.mark.django_db
def test_a_block_does_not_extend_with_further_attempts(api, opted_in):
    """C-406: the expiry is fixed at the moment the threshold was crossed."""
    api, user = opted_in
    api.post(reverse("auth:logout"))
    for _ in range(15):
        api.post(reverse("auth:login"),
                    {"email": user.email, "password": "wrong-password-here"},
                    )
    first = int(api.post(reverse("auth:login"),
                            {"email": user.email, "password": "wrong-password-here"},
                            )["X-RateLimit-Reset"])
    second = int(api.post(reverse("auth:login"),
                             {"email": user.email, "password": "wrong-password-here"},
                             )["X-RateLimit-Reset"])
    assert first == second


@pytest.mark.django_db
def test_case_only_variants_share_one_email_throttle_scope(api, opted_in):
    """C-431/C-432: lowercase-only key, no Unicode normalisation."""
    _, user = opted_in
    api.post(reverse("auth:logout"))
    for _ in range(15):
        api.post(reverse("auth:login"),
                    {"email": user.email.upper(), "password": "wrong-password-here"},
                    )
    blocked = api.post(reverse("auth:login"),
                          {"email": user.email, "password": "wrong-password-here"},
                          )
    assert blocked.status_code == 429


@pytest.mark.django_db
def test_successful_login_clears_the_failure_counter(api, opted_in):
    """C-425: a success before the threshold wipes both scopes."""
    api, user = opted_in
    api.post(reverse("auth:logout"))
    for _ in range(10):
        api.post(reverse("auth:login"),
                    {"email": user.email, "password": "wrong-password-here"},
                    )

    assert api.post(reverse("auth:login"),
                       {"email": user.email, "password": PASSWORD},
                       ).status_code == 200

    api.post(reverse("auth:logout"))
    for _ in range(14):
        response = api.post(reverse("auth:login"),
                               {"email": user.email, "password": "wrong-password-here"},
                               )
        assert response.status_code == 400, "counter was not cleared by the success"


@pytest.mark.django_db
def test_no_rate_limit_headers_on_success_or_plain_failure(api, opted_in):
    """C-424: the three legacy headers appear only on a throttled 429."""
    _, user = opted_in
    api.post(reverse("auth:logout"))
    failure = api.post(reverse("auth:login"),
                          {"email": user.email, "password": "wrong-password-here"},
                          )
    success = api.post(reverse("auth:login"),
                          {"email": user.email, "password": PASSWORD},
                          )
    for response in (failure, success):
        assert "X-RateLimit-Limit" not in response
        assert "X-RateLimit-Remaining" not in response
        assert "X-RateLimit-Reset" not in response


@pytest.mark.django_db
def test_twenty_failed_registrations_from_one_ip_block_the_twenty_first(api):
    """C-429 counts every request; C-426 resets the counter on success.

    So the limit is exercised with *unsuccessful* requests: a duplicate
    address is a real request that reached the endpoint.
    """
    assert register(api, email="taken@example.com").status_code == 201
    for _ in range(20):
        assert register(api, email="taken@example.com").status_code == 400
    blocked = register(api, email="taken@example.com")
    assert blocked.status_code == 429
    assert blocked["X-RateLimit-Limit"] == "20"


@pytest.mark.django_db
def test_login_ip_scope_uses_its_own_sixty_attempt_limit(api):
    """Different email scopes must not inherit the 15-per-email threshold."""
    for index in range(60):
        response = api.post(reverse("auth:login"), {
            "email": f"nobody-{index}@example.com", "password": "wrong-password-here",
        })
        assert response.status_code == 400
    blocked = api.post(reverse("auth:login"), {
        "email": "one-more@example.com", "password": "wrong-password-here",
    })
    assert blocked.status_code == 429
    assert blocked["X-RateLimit-Limit"] == "60"


# ---------------------------------------------------------------------------
# Profile: display name, age, deletion
# ---------------------------------------------------------------------------
@pytest.mark.django_db
def test_patch_display_name_accepts_empty_and_null_as_distinct_states(api, opted_in):
    """C-314 allows empty/whitespace-only; `null` means unset."""
    api, user = opted_in

    assert api.patch(reverse("auth:me"), {"display_name": "  "},
                        ).status_code == 200
    user.refresh_from_db()
    assert user.display_name == "  "

    assert api.patch(reverse("auth:me"), {"display_name": None},
                        ).status_code == 200
    user.refresh_from_db()
    assert user.display_name is None


@pytest.mark.django_db
def test_age_outside_13_to_120_is_rejected(api, opted_in):
    api, _ = opted_in
    for bad in (12, 121):
        response = api.patch(reverse("auth:me"), {"age_years": bad},
                                )
        assert response.status_code == 400


@pytest.mark.django_db
def test_delete_account_writes_an_audit_row_without_identity(api, opted_in):
    """C-381/C-460: the audit row keeps a fresh random key, never the identity."""
    api, user = opted_in
    email_before = user.email
    user_id_before = user.id

    assert api.delete(reverse("auth:me")).status_code == 204
    assert not User.objects.filter(id=user_id_before).exists()

    audit = AccountDeletionAudit.objects.get()
    assert audit.completed_at is not None
    assert audit.completed_at >= audit.requested_at
    assert audit.subject_ref
    assert email_before not in audit.subject_ref
    assert str(user_id_before) not in audit.subject_ref


@pytest.mark.django_db
def test_delete_account_revokes_every_session(api, opted_in):
    api, user = opted_in
    other = api.inner.__class__(enforce_csrf_checks=True)
    other.force_login(user)
    assert other.get(reverse("auth:me")).status_code == 200

    assert api.delete(reverse("auth:me")).status_code == 204
    assert other.get(reverse("auth:me")).status_code == 403


# ---------------------------------------------------------------------------
# Photo (C-196–C-201, no Pillow)
# ---------------------------------------------------------------------------
PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
    "00000049454e44ae426082"
)


@pytest.mark.django_db
def test_png_upload_is_accepted_and_stored_by_hash(api, opted_in):
    from django.core.files.uploadedfile import SimpleUploadedFile

    api, user = opted_in
    upload = SimpleUploadedFile("me.png", PNG_BYTES, content_type="image/png")
    response = api.post(reverse("auth:me-photo"), {"image": upload})
    assert response.status_code == 201

    photo = ProfilePhoto.objects.get(user=user)
    assert photo.content_type == "image/png"
    assert photo.sha256 and len(photo.sha256) == 64
    assert photo.path.startswith("photos/")


@pytest.mark.django_db
def test_declared_type_must_match_the_signature(api, opted_in):
    """C-198: signature, extension, and declared type must agree."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    api, _ = opted_in
    lying = SimpleUploadedFile("me.png", PNG_BYTES, content_type="image/jpeg")
    response = api.post(reverse("auth:me-photo"), {"image": lying})
    assert response.status_code == 400


@pytest.mark.django_db
def test_photo_over_two_mib_is_rejected(api, opted_in):
    from django.core.files.uploadedfile import SimpleUploadedFile

    api, _ = opted_in
    oversized = SimpleUploadedFile(
        "big.png", PNG_BYTES + b"\0" * (2 * 1024 * 1024), content_type="image/png"
    )
    response = api.post(reverse("auth:me-photo"), {"image": oversized})
    assert response.status_code == 400


@pytest.mark.django_db
def test_owner_photo_bytes_carry_the_safety_headers(api, opted_in):
    from django.core.files.uploadedfile import SimpleUploadedFile

    api, _ = opted_in
    api.post(reverse("auth:me-photo"),
                {"image": SimpleUploadedFile("me.png", PNG_BYTES, content_type="image/png")})
    response = api.get(reverse("catalog:profile-photo"))
    assert response.status_code == 200
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Cache-Control"] == "private, no-store"
    assert response["Content-Disposition"].startswith("inline")
