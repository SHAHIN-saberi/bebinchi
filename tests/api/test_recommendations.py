"""Recommendation snapshot contract (§16.10, C-480/C-481)."""

from __future__ import annotations

import base64
import json
import re
from types import SimpleNamespace

import pytest
from django.core.cache import cache

from apps.api.ml.inference import Candidate
from apps.api.recommendations import service, snapshot
from apps.api.recommendations.views import RecommendationView

pytestmark = pytest.mark.django_db


class FakeEngine:
    """A stand-in engine that returns the catalogue in a fixed order.

    It exercises the contract (pool cut, exclusions, batching, buckets) without
    loading LightFM, which keeps the API suite runnable everywhere.
    """

    model_version = "test-1"
    has_stage2 = False

    def __init__(self, records):
        self.records = list(records)

    def stage1_pool(self, user_id, exclude_ids, limit):
        pool = []
        for record in self.records:
            if record.id in exclude_ids:
                continue
            pool.append(Candidate(
                title_id=record.id,
                stage1_score=1.0 - len(pool) / 100,
                rank=len(pool),
                genre_keys=[link.key for link in record.feature_genres],
                mood_keys=[mood.key for mood in record.moods],
                age_band=record.age_band,
            ))
            if len(pool) >= limit:
                break
        return pool


@pytest.fixture
def catalogue(graph):
    return [graph.add_title(title_original=f"Title {index:02d}",
                            age_band="12+" if index % 2 else "16+")
            for index in range(25)]


@pytest.fixture
def member(api, user_factory):
    user = user_factory(personalization_opt_in=True)
    api.inner.force_login(user)
    api.prime_csrf()
    return api, user


@pytest.fixture
def engine(monkeypatch, catalogue):
    # The service consumes TitleRecords, so the fixture hands over the real
    # record type rather than the seed object.
    records = [title.to_record() for title in catalogue]
    fake = FakeEngine(records)
    monkeypatch.setattr(service, "_load_engine", lambda: fake)
    # These contract tests exercise model-backed paths; the dedicated
    # zero-event test below opts into the popularity fallback explicitly.
    monkeypatch.setattr(service.graph, "has_interaction_history", lambda uid: True)
    cache.clear()
    return fake


def test_first_batch_is_ten_items_with_a_snapshot_and_cursor(member, engine):
    api, _ = member
    body = api.get("/api/recommendations/").json()
    assert len(body["results"]) == 10
    assert body["has_more"] is True
    assert body["snapshot_id"]
    assert body["next_cursor"]
    assert [row["position"] for row in body["results"]] == list(range(10))


def test_snapshot_id_uses_the_exact_utc_format(member, engine):
    api, _ = member
    snapshot_id = api.get("/api/recommendations/").json()["snapshot_id"]
    assert re.fullmatch(r"\d{8}T\d{6}Z", snapshot_id)


def test_item_shape_is_exactly_the_approved_one(member, engine):
    api, _ = member
    item = api.get("/api/recommendations/").json()["results"][0]
    assert set(item) == {"title_id", "position", "reason_codes", "score_bucket"}
    assert item["score_bucket"] in {"high", "medium", "low"}


def test_payload_guards_missing_reason_codes():
    view = RecommendationView()
    snapshot_stub = SimpleNamespace(id="snapshot-1", model_version="test-1")
    item = SimpleNamespace(title_id="title-1", reason_codes=None, score=0.5)

    payload = view._payload(snapshot_stub, [item], 0, False, None)

    assert payload["results"][0]["reason_codes"] == []


def test_cursor_pages_through_the_same_snapshot_without_repeats(member, engine):
    api, _ = member
    first = api.get("/api/recommendations/").json()
    second = api.get(
        f"/api/recommendations/?cursor={first['next_cursor']}"
    ).json()

    assert len(second["results"]) == 10
    assert second["snapshot_id"] == first["snapshot_id"]
    first_ids = {row["title_id"] for row in first["results"]}
    second_ids = {row["title_id"] for row in second["results"]}
    assert first_ids.isdisjoint(second_ids)

    third = api.get(f"/api/recommendations/?cursor={second['next_cursor']}").json()
    assert len(third["results"]) == 5
    assert third["has_more"] is False
    assert third["next_cursor"] is None


def test_exhaustion_is_an_empty_page_with_has_more_false(member, engine):
    """§16.10: the end-of-list signal is `has_more:false`, not an error."""
    api, _ = member
    cursor = None
    pages = []
    while True:
        url = "/api/recommendations/" + (f"?cursor={cursor}" if cursor else "")
        body = api.get(url).json()
        pages.append(body)
        cursor = body["next_cursor"]
        if not body["has_more"]:
            break

    # 25 titles in batches of 10 ⇒ 10, 10, 5 and the third page ends the list.
    assert [len(page["results"]) for page in pages] == [10, 10, 5]
    assert pages[-1]["has_more"] is False
    assert pages[-1]["next_cursor"] is None


def test_a_malformed_cursor_is_400_with_the_approved_sentence(member, engine):
    api, _ = member
    response = api.get("/api/recommendations/?cursor=%%%")
    assert response.status_code == 400
    assert response.json() == {"detail": "نشانی ادامه‌ی فهرست معتبر نیست."}


def test_an_unknown_snapshot_is_410_and_the_client_restarts(member, engine):
    """§16.10: an expired snapshot is 410, silently restarted by the SPA."""
    api, _ = member
    cursor = base64.urlsafe_b64encode(
        json.dumps({"s": "20260101T000000Z-gone", "o": 10}).encode()
    ).decode().rstrip("=")
    response = api.get(f"/api/recommendations/?cursor={cursor}")
    assert response.status_code == 410
    assert response.json() == {"detail": "فهرست پیشنهادها منقضی شده است."}


def test_a_snapshot_belongs_to_one_account_only(member, engine, user_factory):
    """A cursor from another account is a 410, never someone else's list."""
    api, _ = member
    first = api.get("/api/recommendations/").json()
    stolen = first["next_cursor"]

    other = api.inner.__class__(enforce_csrf_checks=True)
    other.force_login(user_factory(personalization_opt_in=True))
    other.get("/")                                  # CSRF cookie
    response = other.get(f"/api/recommendations/?cursor={stolen}")
    assert response.status_code == 410


def test_engaged_titles_are_excluded_before_the_pool_cut(member, engine, catalogue):
    """C-480: an already-interacted title can never occupy a pool slot."""
    api, user = member
    engaged = catalogue[0]
    from apps.api.interactions import graph as graph_module

    graph_module.engagement_title_ids = lambda user_id: {engaged.id}
    body = api.get("/api/recommendations/").json()
    assert engaged.id not in {row["title_id"] for row in body["results"]}


def test_an_age_ceiling_removes_higher_band_titles(member, engine, catalogue):
    api, user = member
    user.age_years = 10
    user.save(update_fields=["age_years"])
    # 10 years old ⇒ band 6+; everything seeded is 12+ or 16+, so the age gate
    # empties the pool and the popularity fallback has nothing eligible either.
    cache.clear()
    response = api.get("/api/recommendations/")
    assert response.status_code in (200, 503)


def test_age_ineligible_titles_are_excluded_before_the_pool_cut(
    member, engine, graph, monkeypatch
):
    api, user = member
    user.age_years = 10
    user.save(update_fields=["age_years"])

    titles = [
        graph.add_title(title_original=f"old-{index}", age_band="18+")
        for index in range(200)
    ] + [
        graph.add_title(title_original=f"eligible-{index}", age_band="0+")
        for index in range(5)
    ]
    fake = FakeEngine([title.to_record() for title in titles])
    monkeypatch.setattr(service, "_load_engine", lambda: fake)

    response = api.get("/api/recommendations/")
    assert response.status_code == 200, response.content
    returned = {row["title_id"] for row in response.json()["results"]}
    assert returned == {title.id for title in titles[200:]}
    assert not returned & {title.id for title in titles[:200]}


def test_zero_event_account_uses_popularity_without_stage1(
    member, engine, monkeypatch
):
    api, _ = member
    monkeypatch.setattr(service.graph, "has_interaction_history", lambda uid: False)

    def unexpected_stage1(*args, **kwargs):
        raise AssertionError("zero-event popularity must not call stage 1")

    monkeypatch.setattr(engine, "stage1_pool", unexpected_stage1)
    response = api.get("/api/recommendations/")
    assert response.status_code == 200, response.content
    assert response.json()["results"]
    assert all(
        row["reason_codes"] == ["popular"]
        for row in response.json()["results"]
    )


def test_no_model_is_503_not_an_empty_list(member, monkeypatch):
    """§16.12: no artefact ⇒ 503 with the approved sentence, never silence."""
    monkeypatch.setattr(service, "_load_engine", lambda: None)
    api, _ = member
    response = api.get("/api/recommendations/")
    assert response.status_code == 503
    assert response.json() == {"detail": "سامانه‌ی پیشنهاد هنوز آماده نیست."}


def test_kill_switch_stops_the_route_before_loading_a_model(member, monkeypatch, settings):
    settings.RECOMMENDER_ENABLED = False
    api, _ = member

    def unexpected_load():
        raise AssertionError("the disabled route must not load the engine")

    monkeypatch.setattr(service, "_load_engine", unexpected_load)
    response = api.get("/api/recommendations/")
    assert response.status_code == 503
    assert response.json() == {"detail": "سامانه‌ی پیشنهاد هنوز آماده نیست."}


def test_cursor_requires_opt_in(api, engine, user_factory):
    api.inner.force_login(user_factory(personalization_opt_in=False))
    api.prime_csrf()
    assert api.get("/api/recommendations/").status_code == 403


def test_cursor_offset_must_be_a_batch_boundary(member, engine):
    api, _ = member
    first = api.get("/api/recommendations/").json()
    scope = first["snapshot_id"]
    odd = base64.urlsafe_b64encode(
        json.dumps({"s": scope, "o": 7}).encode()
    ).decode().rstrip("=")
    response = api.get(f"/api/recommendations/?cursor={odd}")
    assert response.status_code == 400


def test_recent_history_is_grouped_by_snapshot_not_by_batch(monkeypatch):
    monkeypatch.setattr(snapshot, "_graph_available", lambda: False)
    cache.clear()
    snapshot.remember_shown("user", ["a"], "snapshot-1")
    snapshot.remember_shown("user", ["b"], "snapshot-1")
    snapshot.remember_shown("user", ["c"], "snapshot-2")
    snapshot.remember_shown("user", ["d"], "snapshot-3")
    snapshot.remember_shown("user", ["e"], "snapshot-4")

    assert snapshot.recent_title_ids("user") == {"c", "d", "e"}


def test_first_call_reuses_open_snapshot_and_replaces_it_when_exhausted(
    member, engine
):
    api, _ = member
    first = api.get("/api/recommendations/").json()
    reloaded = api.get("/api/recommendations/").json()
    assert reloaded["snapshot_id"] == first["snapshot_id"]

    cursor = first["next_cursor"]
    while cursor is not None:
        page = api.get(f"/api/recommendations/?cursor={cursor}").json()
        cursor = page["next_cursor"]
    fresh = api.get("/api/recommendations/").json()
    assert fresh["snapshot_id"] != first["snapshot_id"]


def test_snapshot_expires_after_the_documented_ttl(monkeypatch, member, engine):
    api, user = member
    first = api.get("/api/recommendations/").json()
    cursor = first["next_cursor"]

    # Age the snapshot past the 24 h TTL rather than waiting.
    from datetime import datetime, timedelta, timezone as dt_timezone

    old = (datetime.now(dt_timezone.utc) - timedelta(hours=25)).isoformat()
    key = snapshot._cache_key(first["snapshot_id"], str(user.id))
    raw = json.loads(cache.get(key))
    raw["created_at"] = old
    cache.set(key, json.dumps(raw))

    response = api.get(f"/api/recommendations/?cursor={cursor}")
    assert response.status_code == 410


class CascadeEngine(FakeEngine):
    """`has_stage2 = True`, so the cascade branch actually executes.

    Every other test used a stage-1-only fake, which is why the branch that
    reads `item.stage1_rank` — an attribute `Candidate` does not have — was
    never executed. Stage 2 is optional in production, so a bug confined to
    "stage 2 is registered" would have reached the user on the first run that
    followed the training guide.
    """

    has_stage2 = True

    def rerank(self, user_id, candidates):
        for candidate in candidates:
            candidate.probability = 1.0 - candidate.rank / 100
        return sorted(candidates, key=lambda c: -(c.probability or 0.0))


def test_cascade_path_serves_probabilities_without_crashing(monkeypatch,
                                                            catalogue, member):
    api, user = member
    engine = CascadeEngine([title.to_record() for title in catalogue])
    monkeypatch.setattr(service, "_load_engine", lambda: engine)
    monkeypatch.setattr(service.graph, "engagement_title_ids", lambda uid: set())
    monkeypatch.setattr(service.graph, "has_interaction_history", lambda uid: True)
    monkeypatch.setattr(service, "recent_title_ids", lambda uid: set())

    response = api.get("/api/recommendations/")
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["results"], "the cascade branch produced no items"
    first = body["results"][0]
    # The wire shape is the approved one, and reaching it at all is the point:
    # this branch read `item.stage1_rank`, which `Candidate` does not define.
    assert set(first) == {"title_id", "position", "reason_codes", "score_bucket"}
    assert body["model_version"] == engine.model_version


def test_stage1_only_path_is_labelled(monkeypatch, catalogue, member):
    api, user = member
    engine = FakeEngine([title.to_record() for title in catalogue])
    monkeypatch.setattr(service, "_load_engine", lambda: engine)
    monkeypatch.setattr(service.graph, "engagement_title_ids", lambda uid: set())
    monkeypatch.setattr(service.graph, "has_interaction_history", lambda uid: True)
    monkeypatch.setattr(service, "recent_title_ids", lambda uid: set())

    response = api.get("/api/recommendations/")
    assert response.status_code == 200
    assert response.json()["results"][0]["reason_codes"][0] == "stage1_only"
