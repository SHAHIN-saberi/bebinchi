"""Catalog contract tests (§16.10, C-138, C-140–C-159, C-256–C-263)."""

from __future__ import annotations

import pytest

from apps.api.catalog import repository

pytestmark = pytest.mark.django_db


def seed(graph):
    drama = graph.add_title(
        title_fa="جدایی نادر از سیمین", title_original="A Separation",
        title_en="A Separation", release_year=2011, age_band="12+",
        genres=[("drama", "genre")], moods=["melancholic"],
    )
    horror = graph.add_title(
        title_fa="هیولا", title_original="Monster", release_year=2014,
        content_type="animation", animation_subtype="series",
        age_band="16+", age_is_fallback=True,
        genres=[("horror", "genre"), ("mecha", "subgenre")], moods=["dark"],
    )
    # An unassessed band counts as the fallback band everywhere (C-494).
    unknown_age = graph.add_title(
        title_fa="ناشناخته", title_original="Unknown", release_year=1999,
        age_band=None, age_numeric=None, age_is_fallback=False,
    )
    return drama, horror, unknown_age


def test_list_is_public_and_uses_the_approved_envelope(api, graph):
    """C-138: catalog reads need no session; C-140: count/next/previous/results."""
    seed(graph)
    response = api.get("/api/titles/")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"count", "next", "previous", "results"}
    assert body["count"] == 3
    assert body["previous"] is None


def test_list_item_fields_are_exactly_the_approved_ones(api, graph):
    """§16.10 list item: no synopsis, no cast, no moods, poster always null."""
    seed(graph)
    item = api.get("/api/titles/").json()["results"][0]
    assert set(item) == {
        "id", "title_fa", "title_original", "title_en", "content_type",
        "animation_subtype", "release_year", "age_band",
        "age_rating_is_fallback", "genres", "poster_url",
    }
    assert item["poster_url"] is None


def test_audience_facet_never_appears_as_a_genre(api, graph):
    """C-469/C-505: an audience tag is not a genre on the wire."""
    title = graph.add_title(
        title_original="Anime Thing", content_type="animation",
        genres=[("shounen", "audience"), ("action", "genre")],
    )
    item = api.get(f"/api/titles/{title.id}/").json()
    keys = {genre["key"] for genre in item["genres"]}
    assert keys == {"action"}


def test_unknown_age_band_is_rendered_as_the_fallback_plus_a_warning(api, graph):
    """C-074/C-494: an unassessed title is never shown as an empty badge."""
    _, _, unknown = seed(graph)
    item = next(
        row for row in api.get("/api/titles/").json()["results"]
        if row["id"] == unknown.id
    )
    assert item["age_band"] == "12+"
    assert item["age_rating_is_fallback"] is True

    detail = api.get(f"/api/titles/{unknown.id}/").json()
    assert detail["age_warning_fa"] == "ممکن است رده‌بندی سنی دقیق نباشد"


def test_genre_labels_are_persian(api, graph):
    seed(graph)
    rows = api.get("/api/titles/").json()["results"]
    drama = next(row for row in rows if row["title_original"] == "A Separation")
    assert drama["genres"] == [{"key": "drama", "label_fa": "درام"}]


def test_filters_combine_and_unknown_values_are_ignored(api, graph):
    seed(graph)
    assert api.get("/api/titles/?content_type=animation").json()["count"] == 1
    assert api.get("/api/titles/?genre=drama").json()["count"] == 1
    assert api.get("/api/titles/?mood=dark").json()["count"] == 1
    # An unknown filter value must show the catalogue, not an error page.
    unknown = api.get("/api/titles/?genre=not_a_genre")
    assert unknown.status_code == 200
    assert unknown.json()["count"] == 3


def test_age_band_max_means_that_band_and_below(api, graph):
    """§16.10: `age_band_max` is a ceiling, not an equality filter.

    Seeded bands are 12+, 16+ and unassessed; the unassessed one is counted as
    the fallback band `12+` (C-494), so the ceiling admits two of three.
    """
    seed(graph)
    # `+` must be percent-encoded in a query string; an unencoded `+` arrives
    # as a space and is then an unknown value, which §16.10 says to ignore.
    assert api.get("/api/titles/?age_band_max=12%2B").json()["count"] == 2
    assert api.get("/api/titles/?age_band_max=16%2B").json()["count"] == 3


def test_unencoded_plus_is_an_unknown_value_not_an_error(api, graph):
    """A hand-typed `age_band_max=12+` must not 500 or 400 — just be ignored."""
    seed(graph)
    response = api.get("/api/titles/?age_band_max=12+")
    assert response.status_code == 200
    assert response.json()["count"] == 3


def test_search_is_case_insensitive_and_trimmed(api, graph):
    seed(graph)
    assert api.get("/api/titles/?q=  separation  ").json()["count"] == 1


@pytest.mark.parametrize("bad", ["abc", "0", "-3", "1.5"])
def test_malformed_page_is_a_400_with_detail(api, graph, bad):
    """C-146: a bad `page` is a 400 in the governed body shape."""
    seed(graph)
    response = api.get(f"/api/titles/?page={bad}")
    assert response.status_code == 400
    assert set(response.json()) == {"detail"}


def test_age_filter_actually_reaches_the_repository(api, graph):
    """Guard against a filter that is parsed but never applied."""
    drama, _, _ = seed(graph)
    graph.titles[drama.id].age_band = "18+"
    body = api.get("/api/titles/?age_band_max=12%2B").json()
    ids = {row["id"] for row in body["results"]}
    assert drama.id not in ids
    # 16+ is out of range and the 18+ title is now out too; the unassessed
    # one remains, counted at the fallback band.
    assert body["count"] == 1


def test_page_size_is_clamped_at_one_hundred(api, graph):
    """C-143: a request above the maximum is capped, not refused."""
    for index in range(105):
        graph.add_title(title_original=f"Title {index:03d}")
    body = api.get("/api/titles/?page_size=1000").json()
    assert len(body["results"]) == 100


def test_page_beyond_the_last_is_a_404(api, graph):
    """C-147: a page past the end is 404, not an empty envelope."""
    seed(graph)
    response = api.get("/api/titles/?page=99")
    assert response.status_code == 404
    assert response.json() == {"detail": "موردی پیدا نشد."}


def test_detail_adds_synopsis_and_credits_but_not_the_email_of_anyone(api, graph):
    drama, _, _ = seed(graph)
    graph.titles[drama.id].synopsis_fa = "خلاصه"
    graph.titles[drama.id].credits = [
        {"person_id": "p1", "name": "اصغر فرهادی", "role": "director",
         "billing_order": None},
        {"person_id": "p2", "name": "لیلا حاتمی", "role": "actor", "billing_order": 0},
    ]
    body = api.get(f"/api/titles/{drama.id}/").json()
    assert body["synopsis_fa"] == "خلاصه"
    assert body["directors"][0]["name"] == "اصغر فرهادی"
    assert body["cast"][0]["name"] == "لیلا حاتمی"
    assert "email" not in str(body)


def test_unknown_title_id_is_404_with_detail(api, graph):
    response = api.get("/api/titles/00000000-0000-4000-8000-000000000000/")
    assert response.status_code == 404
    assert response.json() == {"detail": "موردی پیدا نشد."}


def test_batch_title_read_preserves_recommendation_feature_fields(monkeypatch):
    captured = {}
    row = {
        "id": "t1", "title_original": "Title", "content_type": "film",
        "genres": [{"key": "drama", "layer": "genre", "intensity": None}],
        "moods": [{"key": "warm", "intensity": 4}],
        "credits": [{"person_id": "p1", "name": "Director", "role": "director"}],
        "relations": [{"relation": "part_of_series", "target_id": "s1", "target_title": "Series"}],
        "advisories": [{"key": "violence", "presence": "present", "severity": 2}],
        "languages": ["fa"], "countries": ["IR"],
    }

    def fake_run(query, **params):
        captured["query"] = query
        captured["params"] = params
        return [row]

    monkeypatch.setattr(repository, "_run", fake_run)
    records = repository.titles_by_ids(["t1"])
    record = records["t1"]
    assert record.moods[0].intensity == 4
    assert record.credits[0].role == "director"
    assert record.relations[0].target_id == "s1"
    assert record.advisories[0].presence == "present"
    assert record.advisories[0].severity == 2
    assert record.languages == ["fa"] and record.countries == ["IR"]
    for fragment in ("HAS_MOOD", "HAS_ADVISORY", "VOICE_ACTED_IN", "IN_LANGUAGE", "FROM_COUNTRY"):
        assert fragment in captured["query"]
    assert captured["params"] == {"ids": ["t1"]}


def test_detail_title_read_preserves_the_complete_internal_projection(monkeypatch):
    captured = {}
    row = {
        "id": "t1", "title_original": "Title", "content_type": "film",
        "genres": [], "moods": [],
        "advisories": [{"key": "violence", "presence": "present", "severity": 2}],
        "credits": [], "relations": [], "languages": ["fa"], "countries": ["IR"],
    }

    def fake_run(query, **params):
        captured["query"] = query
        captured["params"] = params
        return [row]

    monkeypatch.setattr(repository, "_run", fake_run)
    record = repository.get_title("t1")
    assert record.advisories[0].key == "violence"
    assert record.languages == ["fa"] and record.countries == ["IR"]
    query = captured["query"]
    for fragment in ("HAS_ADVISORY", "IN_LANGUAGE", "FROM_COUNTRY"):
        assert fragment in query
    # Each OPTIONAL MATCH must carry every previously collected collection
    # forward; dropping one silently removes features from the read model.
    assert "WITH t, genres, moods, advisories, credits, relations, languages," in query
    assert captured["params"] == {"title_id": "t1"}


def test_poster_endpoint_serves_cached_local_poster_and_404_when_missing(api, graph, tmp_path, settings):
    drama, _, _ = seed(graph)
    settings.DATA_ROOT = tmp_path
    missing_resp = api.get(f"/api/titles/{drama.id}/poster/")
    assert missing_resp.status_code == 404

    posters_dir = tmp_path / "posters"
    posters_dir.mkdir(parents=True, exist_ok=True)
    jpeg_bytes = b"\xff\xd8\xff\xe0" + b"\x00" * 32
    (posters_dir / f"{drama.id}.jpg").write_bytes(jpeg_bytes)

    list_item = next(
        row for row in api.get("/api/titles/").json()["results"]
        if row["id"] == drama.id
    )
    assert list_item["poster_url"] == f"/api/titles/{drama.id}/poster/"

    poster_resp = api.get(list_item["poster_url"])
    assert poster_resp.status_code == 200
    assert poster_resp["Content-Type"] == "image/jpeg"
    assert poster_resp.content == jpeg_bytes
