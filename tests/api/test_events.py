"""Event and rating contract tests (§16.7, C-473–C-476)."""

from __future__ import annotations

from django.utils import timezone
import pytest

pytestmark = pytest.mark.django_db


@pytest.fixture
def member(api, user_factory):
    """An opted-in session that sends the CSRF token exactly as the SPA does."""
    user = user_factory(personalization_opt_in=True)
    api.inner.force_login(user)
    api.prime_csrf()                      # the shell sets the csrftoken cookie
    return api, user


def event(title_id, **overrides):
    now = timezone.now()
    payload = {
        "event_type": "CLICKED",
        "title_id": str(title_id),
        "created_at_utc": now.isoformat(),
        "local_date": now.date().isoformat(),
        "local_time": "21:30",
        "utc_offset_minutes": 210,
        **overrides,
    }
    return payload


def post(api, *events):
    return api.post("/api/interactions/events/", {"events": list(events)})


def test_opt_in_is_required_to_log_an_event(api, graph, user_factory):
    """C-137: recommendations/events/ratings need a session *and* opt-in."""
    title = graph.add_title(title_original="A")
    api.inner.force_login(user_factory(personalization_opt_in=False))
    response = post(api, event(title.id))
    assert response.status_code == 403


def test_anonymous_event_is_refused(api, graph):
    title = graph.add_title(title_original="A")
    assert post(api, event(title.id)).status_code == 403


def test_a_batch_is_all_or_nothing(member, graph):
    """§16.10: a rejected item rejects the batch; nothing is partially stored."""
    api, _ = member
    good = graph.add_title(title_original="Good")
    response = post(
        api,
        event(good.id),
        event(good.id, event_type="NOT_AN_EVENT"),
    )
    assert response.status_code == 400
    assert graph.events == []


def test_batch_size_is_one_to_twenty(member, graph):
    api, _ = member
    title = graph.add_title(title_original="A")
    assert post(api).status_code == 400
    assert post(api, *[event(title.id) for _ in range(21)]).status_code == 400
    assert post(api, *[event(title.id) for _ in range(20)]).status_code == 204


def test_shown_requires_an_exposure_and_a_position(member, graph):
    api, user = member
    title = graph.add_title(title_original="A")
    exposure = graph.create_exposure(user.id, "snap", 0, [title.id])

    no_exposure = post(api, event(title.id, event_type="SHOWN"))
    assert no_exposure.status_code == 400
    assert "exposure_id" in no_exposure.json()

    no_position = post(api, event(title.id, event_type="SHOWN", exposure_id=exposure))
    assert no_position.status_code == 400
    assert "list_position" in no_position.json()

    ok = post(api, event(title.id, event_type="SHOWN", exposure_id=exposure,
                         list_position=0))
    assert ok.status_code == 204


def test_skipped_must_match_the_exposure_and_its_position(member, graph):
    """§16.7: a skip whose title or position disagrees is rejected."""
    api, user = member
    first = graph.add_title(title_original="First")
    second = graph.add_title(title_original="Second")
    exposure = graph.create_exposure(user.id, "snap", 0, [first.id])

    not_in_exposure = post(
        api, event(second.id, event_type="SKIPPED", exposure_id=exposure,
                   list_position=0)
    )
    assert not_in_exposure.status_code == 400
    assert not_in_exposure.json() == {
        "exposure_id": ["این رویداد به نمایش انتخاب‌شده مربوط نیست."]
    }

    wrong_position = post(
        api, event(first.id, event_type="SKIPPED", exposure_id=exposure,
                   list_position=3)
    )
    assert wrong_position.status_code == 400
    assert graph.events == []


def test_local_time_must_be_hh_mm(member, graph):
    api, _ = member
    title = graph.add_title(title_original="A")
    for bad in ("24:00", "9:5", "12:60", "noon"):
        response = post(api, event(title.id, local_time=bad))
        assert response.status_code == 400, bad
        assert "local_time" in response.json()


def test_offset_must_be_a_multiple_of_fifteen_in_range(member, graph):
    api, _ = member
    title = graph.add_title(title_original="A")
    for bad in (7, -900, 900):
        response = post(api, event(title.id, utc_offset_minutes=bad))
        assert response.status_code == 400, bad


def test_clock_skew_beyond_48_hours_is_rejected(member, graph):
    api, _ = member
    title = graph.add_title(title_original="A")
    stale = (timezone.now() - timezone.timedelta(hours=49)).isoformat()
    response = post(api, event(title.id, created_at_utc=stale))
    assert response.status_code == 400
    assert "created_at_utc" in response.json()


def test_rating_accepts_zero_because_zero_is_a_real_value(member, graph):
    """C-001: `0` means strongest dislike; it is never "missing"."""
    api, _ = member
    title = graph.add_title(title_original="A")
    response = api.post("/api/ratings/", {"title_id": title.id, "value": 0})
    assert response.status_code == 201
    assert response.json()["value"] == 0


@pytest.mark.parametrize("bad", [11, -1, 5.5, "not a number"])
def test_rating_outside_zero_to_ten_or_non_integer_is_rejected(member, graph, bad):
    api, _ = member
    title = graph.add_title(title_original="A")
    response = api.post("/api/ratings/", {"title_id": title.id, "value": bad})
    assert response.status_code == 400
    assert "value" in response.json()


def test_a_second_rating_supersedes_rather_than_edits(member, graph):
    """C-111: history is kept; the newest non-superseded node is current."""
    api, _ = member
    title = graph.add_title(title_original="A")
    first = api.post("/api/ratings/", {"title_id": title.id, "value": 3})
    second = api.post("/api/ratings/", {"title_id": title.id, "value": 9})
    assert first.status_code == second.status_code == 201
    assert len(graph.ratings) == 2
    assert first.json()["id"] != second.json()["id"]


def test_rating_a_title_outside_the_catalogue_is_rejected(member, graph):
    api, _ = member
    response = api.post(
        "/api/ratings/",
        {"title_id": "00000000-0000-4000-8000-000000000000", "value": 5},
    )
    assert response.status_code == 400
    assert response.json() == {"title_id": ["این اثر در کاتالوگ نیست."]}
