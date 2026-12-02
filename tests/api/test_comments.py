"""Comment and moderation contract tests (C-209–C-245)."""

from __future__ import annotations

import pytest

from apps.api.comments.models import Comment, CommentStatus, ModerationAction, ModerationEvent

pytestmark = pytest.mark.django_db


@pytest.fixture
def title(graph):
    return graph.add_title(title_original="A Separation", title_fa="جدایی")


@pytest.fixture
def member(api, user_factory):
    user = user_factory(personalization_opt_in=True)
    api.inner.force_login(user)
    api.prime_csrf()
    return api, user


def submit(api, title_id, body="نظر من", spoiler=False):
    return api.post(f"/api/titles/{title_id}/comments/",
                    {"body": body, "contains_spoiler": spoiler})


def test_a_new_comment_is_pending_and_hidden_from_other_users(api, member, title, user_factory):
    """C-209: new comments need approval before anyone else sees them."""
    api, author = member
    created = submit(api, title.id)
    assert created.status_code == 201
    assert created.json()["status"] == "pending"

    other = api.inner.__class__(enforce_csrf_checks=True)
    other.force_login(user_factory(personalization_opt_in=True))
    seen = other.get(f"/api/titles/{title.id}/comments/").json()
    assert seen["results"] == []


def test_the_author_sees_their_own_pending_comment_with_its_status(member, title):
    """C-219: the author is told why nothing appeared."""
    api, _ = member
    submit(api, title.id)
    body = api.get(f"/api/titles/{title.id}/comments/").json()
    assert len(body["results"]) == 1
    assert body["results"][0]["status"] == "pending"
    assert body["results"][0]["is_own"] is True


def test_whitespace_only_is_rejected_and_nothing_is_trimmed(member, title):
    """C-215/C-217: `str.isspace()` decides emptiness; the text is stored as-is."""
    api, _ = member
    assert submit(api, title.id, body="   ").status_code == 400
    assert submit(api, title.id, body="\u2003\u00a0").status_code == 400

    padded = "  متن با فاصله‌ی دو طرف  "
    assert submit(api, title.id, body=padded).status_code == 201
    assert Comment.objects.get().body == padded


def test_body_is_capped_at_one_thousand_code_points(member, title):
    api, _ = member
    assert submit(api, title.id, body="ب" * 1000).status_code == 201
    assert submit(api, title.id, body="ب" * 1001).status_code == 400


def test_attribution_uses_the_approved_fallback(member, title, user_factory):
    """C-231: an unset display name reads «کاربر», never an email."""
    api, author = member
    submit(api, title.id)
    comment = Comment.objects.get()
    comment.status = CommentStatus.APPROVED
    comment.save()

    body = api.get(f"/api/titles/{title.id}/comments/").json()
    assert body["results"][0]["author"] == {"display_name": "کاربر"}
    assert author.email not in str(body)


def test_editing_an_approved_comment_sends_it_back_to_the_queue(member, title):
    """C-234: approval was for the old text; the edit is a resubmission."""
    api, _ = member
    submit(api, title.id)
    comment = Comment.objects.get()
    comment.status = CommentStatus.APPROVED
    comment.save()

    edited = api.patch(f"/api/comments/{comment.id}/", {"body": "متن تازه"})
    assert edited.status_code == 200
    assert edited.json()["status"] == "pending"
    assert ModerationEvent.objects.filter(
        action=ModerationAction.RESUBMITTED
    ).exists()


def test_author_can_delete_their_own_comment_and_the_body_is_gone(member, title):
    """C-235/C-236: the body is physically deleted, only metadata remains."""
    api, _ = member
    submit(api, title.id)
    comment = Comment.objects.get()
    assert api.delete(f"/api/comments/{comment.id}/").status_code == 204
    assert not Comment.objects.filter(id=comment.id).exists()
    assert ModerationEvent.objects.filter(
        action=ModerationAction.DELETED_BY_AUTHOR
    ).exists()


def test_one_pending_comment_per_title_per_author(member, title):
    api, _ = member
    assert submit(api, title.id).status_code == 201
    duplicate = submit(api, title.id, body="نظر دوم")
    assert duplicate.status_code == 400
    assert "body" in duplicate.json()


def test_eleven_submissions_in_a_day_are_rate_limited(api, member, graph):
    """C-233: 10 per rolling 24 h, then the generic 429 body."""
    api, _ = member
    for index in range(10):
        other = graph.add_title(title_original=f"T{index}")
        assert submit(api, other.id).status_code == 201

    eleventh = graph.add_title(title_original="T11")
    blocked = submit(api, eleventh.id)
    assert blocked.status_code == 429
    assert blocked.json()["detail"].startswith("درخواست شما موقتاً محدود شده است")
    assert blocked["Retry-After"] == str(24 * 3600)


def test_commenting_requires_opt_in(api, graph, user_factory, title):
    api.inner.force_login(user_factory(personalization_opt_in=False))
    api.prime_csrf()
    assert submit(api, title.id).status_code == 403


def test_commenting_on_an_unknown_title_is_404(member, graph):
    api, _ = member
    assert submit(api, "00000000-0000-4000-8000-000000000000").status_code == 404


def test_comment_list_is_newest_first_in_batches_of_ten(member, graph, user_factory):
    """§16.10: 10 per batch, ordered by (created_at DESC, id DESC)."""
    api, author = member
    title = graph.add_title(title_original="Many")
    for index in range(12):
        comment = Comment.objects.create(
            title_id=title.id, author=author, body=f"نظر {index}",
            status=CommentStatus.APPROVED,
        )
    first = api.get(f"/api/titles/{title.id}/comments/").json()
    assert len(first["results"]) == 10
    assert first["has_more"] is True

    second = api.get(
        f"/api/titles/{title.id}/comments/?cursor={first['next_cursor']}"
    ).json()
    assert len(second["results"]) == 2
    assert second["has_more"] is False
    assert second["next_cursor"] is None


def test_a_bad_comment_cursor_is_400_with_the_approved_sentence(member, title):
    api, _ = member
    response = api.get(f"/api/titles/{title.id}/comments/?cursor=not-a-cursor")
    assert response.status_code == 400
    assert response.json() == {"detail": "نشانی ادامه‌ی فهرست معتبر نیست."}


def test_a_cursor_from_another_title_is_rejected(member, graph, title):
    """The cursor is scoped to one title and one user (§16.10)."""
    api, author = member
    other = graph.add_title(title_original="Other")
    for index in range(11):
        Comment.objects.create(
            title_id=other.id, author=author, body=f"c{index}",
            status=CommentStatus.APPROVED,
        )
    first = api.get(f"/api/titles/{other.id}/comments/").json()
    assert first["has_more"] is True

    wrong = api.get(f"/api/titles/{title.id}/comments/?cursor={first['next_cursor']}")
    assert wrong.status_code == 400
