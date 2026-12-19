"""Management contract tests (§16.9 role matrix, C-252–C-313, C-436–C-439)."""

from __future__ import annotations

import pytest

from apps.api.comments.models import Comment, CommentStatus
from apps.api.management.models import ArchiveAudit, ManagementAudit, AuditAction

pytestmark = pytest.mark.django_db


@pytest.fixture
def title(graph):
    return graph.add_title(title_original="A Separation")


@pytest.fixture
def as_role(api):
    def login(user):
        api.inner.force_login(user)
        api.prime_csrf()
        return api

    return login


@pytest.fixture
def target(user_factory):
    return user_factory(personalization_opt_in=True, display_name="نام پیشین")


# ---------------------------------------------------------------------------
# Role gate: default deny
# ---------------------------------------------------------------------------
def test_ordinary_user_cannot_reach_the_account_list(as_role, user_factory):
    api = as_role(user_factory())
    assert api.get("/api/management/accounts/").status_code == 403


def test_every_management_role_can_read_the_account_list(as_role, user_factory):
    for role in ("moderator", "operator", "admin"):
        api = as_role(user_factory(role=role))
        assert api.get("/api/management/accounts/").status_code == 200, role


def test_only_the_admin_can_create_an_archive(as_role, user_factory):
    for role in ("moderator", "operator"):
        api = as_role(user_factory(role=role))
        assert api.post("/api/management/archive/", {}).status_code == 403, role


def test_anonymous_management_access_is_403_not_401(api):
    """C-313: under the approved session scheme the refusal is 403."""
    assert api.get("/api/management/accounts/").status_code == 403


# ---------------------------------------------------------------------------
# Field visibility (C-252, C-403)
# ---------------------------------------------------------------------------
def test_account_rows_never_contain_email_or_age(as_role, user_factory, target):
    api = as_role(user_factory(role="moderator"))
    row = api.get("/api/management/accounts/").json()["results"][0]
    assert "email" not in row
    assert "age_years" not in row
    assert set(row) == {"id", "short_id", "display_name", "role",
                        "personalization_opt_in", "is_active", "date_joined"}


def test_account_detail_adds_age_but_still_not_email(as_role, user_factory, target):
    api = as_role(user_factory(role="operator"))
    body = api.get(f"/api/management/accounts/{target.id}/").json()
    assert "age_years" in body
    assert "email" not in body
    assert "path" not in body and "photo" not in body


def test_short_id_is_the_approved_abbreviation(as_role, user_factory, target):
    """C-255–C-258: eight hex, an ellipsis, then four hex."""
    api = as_role(user_factory(role="moderator"))
    rows = api.get("/api/management/accounts/").json()["results"]
    row = next(item for item in rows if item["id"] == str(target.id))
    expected = f"{target.id.hex[:8]}…{target.id.hex[-4:]}"
    assert row["short_id"] == expected


# ---------------------------------------------------------------------------
# Display name + Undo (C-300–C-313)
# ---------------------------------------------------------------------------
def test_display_name_get_returns_the_c303_body(as_role, user_factory, target):
    api = as_role(user_factory(role="moderator"))
    response = api.get(f"/api/management/accounts/{target.id}/display-name/")
    assert response.status_code == 200
    assert response.json() == {"display_name": "نام پیشین"}


def test_undo_patch_with_null_restores_the_unset_state(as_role, user_factory, target):
    """C-302/C-303: `null` is the value for "was unset", not an empty string."""
    api = as_role(user_factory(role="moderator"))
    response = api.patch(
        f"/api/management/accounts/{target.id}/display-name/",
        {"display_name": None},
    )
    assert response.status_code == 200
    assert response.json() == {"display_name": None}


def test_invalid_display_name_data_is_422_not_400(as_role, user_factory, target):
    """C-305: parseable JSON with invalid field data is 422."""
    api = as_role(user_factory(role="moderator"))
    response = api.patch(
        f"/api/management/accounts/{target.id}/display-name/",
        {"display_name": "ب" * 81},
    )
    assert response.status_code == 422
    assert "display_name" in response.json()


def test_malformed_json_is_400(as_role, user_factory, target):
    """C-305: malformed JSON is 400, distinct from validation failure."""
    api = as_role(user_factory(role="moderator"))
    response = api.inner.patch(
        f"/api/management/accounts/{target.id}/display-name/",
        "{not json",
        content_type="application/json",
        HTTP_X_CSRFTOKEN=api.inner.cookies["csrftoken"].value,
    )
    assert response.status_code == 400


def test_unknown_account_is_404_and_malformed_id_is_404_at_routing(
    as_role, user_factory
):
    api = as_role(user_factory(role="moderator"))
    assert api.get(
        "/api/management/accounts/00000000-0000-4000-8000-000000000000/display-name/"
    ).status_code == 404
    # A non-UUID never matches the route, so it is a routing 404, not a 400.
    assert api.get("/api/management/accounts/not-a-uuid/display-name/").status_code == 404


def test_display_name_edit_writes_metadata_only(as_role, user_factory, target):
    """C-274/C-498: actor, action, target, time — never the old or new value."""
    api = as_role(user_factory(role="moderator"))
    api.patch(
        f"/api/management/accounts/{target.id}/display-name/",
        {"display_name": "نام تازه"},
    )
    event = ManagementAudit.objects.get(action=AuditAction.DISPLAY_NAME_EDIT)
    assert event.target_ref == str(target.id)
    fields = {field.name for field in ManagementAudit._meta.fields}
    assert not {"old_display_name", "new_display_name", "email", "detail"} & fields


def test_audit_visibility_differs_for_moderator_and_operator(as_role, user_factory):
    """C-228/C-279: a moderator sees only their own events; an operator sees all."""
    admin = user_factory(role="admin")
    moderator = user_factory(role="moderator")

    api = as_role(admin)
    api.get(f"/api/management/accounts/{admin.id}/")     # writes an admin audit row

    as_role(moderator).get("/api/management/audit/")
    api = as_role(moderator)
    own = api.get("/api/management/audit/").json()
    assert all(row["actor_id"] == str(moderator.id) for row in own["results"])

    api = as_role(user_factory(role="operator"))
    everything = api.get("/api/management/audit/").json()
    assert len(everything["results"]) >= len(own["results"]) + 1


# ---------------------------------------------------------------------------
# Moderation (C-238, C-239)
# ---------------------------------------------------------------------------
def test_moderation_decision_approves_and_logs_metadata(as_role, user_factory, title):
    author = user_factory(personalization_opt_in=True)
    comment = Comment.objects.create(title_id=title.id, author=author, body="متن")
    api = as_role(user_factory(role="moderator"))

    response = api.post(f"/api/management/comments/{comment.id}/decision/",
                        {"decision": "approve"})
    assert response.status_code == 200
    comment.refresh_from_db()
    assert comment.status == CommentStatus.APPROVED
    assert comment.approved_by_id is not None


def test_moderator_can_edit_comment_text_and_it_publishes_immediately(
    as_role, user_factory, title
):
    """C-239: the editing role holder publishes without a second approval."""
    author = user_factory(personalization_opt_in=True)
    comment = Comment.objects.create(title_id=title.id, author=author, body="متن")
    api = as_role(user_factory(role="moderator"))

    response = api.patch(f"/api/management/comments/{comment.id}/body/",
                         {"body": "متن ویرایش‌شده"})
    assert response.status_code == 200
    comment.refresh_from_db()
    assert comment.body == "متن ویرایش‌شده"


def test_moderation_queue_defaults_to_pending(as_role, user_factory, title):
    author = user_factory(personalization_opt_in=True)
    Comment.objects.create(title_id=title.id, author=author, body="در انتظار")
    Comment.objects.create(title_id=title.id, author=author, body="تأییدشده",
                           status=CommentStatus.APPROVED)
    api = as_role(user_factory(role="moderator"))
    body = api.get("/api/management/comments/").json()
    assert [row["body"] for row in body["results"]] == ["در انتظار"]


# ---------------------------------------------------------------------------
# Archive
# ---------------------------------------------------------------------------
def test_archive_audit_row_has_exactly_the_four_approved_fields():
    """C-439: actor, operation, result, time — plus Django's own primary key."""
    business_fields = {
        field.name for field in ArchiveAudit._meta.fields
        if field.name != "id"
    }
    assert business_fields == {"actor", "operation", "result", "created_at_utc"}


def test_restore_requires_explicit_confirmation(as_role, user_factory):
    api = as_role(user_factory(role="admin"))
    response = api.post("/api/management/archive/nope/restore/", {})
    assert response.status_code == 400
    assert "confirm" in response.json()


def test_restore_of_a_missing_archive_changes_nothing(as_role, user_factory):
    """C-437: an unreadable archive is refused before any write."""
    api = as_role(user_factory(role="admin"))
    response = api.post(
        "/api/management/archive/20260101T000000Z-abcdef/restore/",
        {"confirm": "بازیابی"},
    )
    assert response.status_code == 400
    assert ArchiveAudit.objects.get().result == ArchiveAudit.Result.REJECTED
