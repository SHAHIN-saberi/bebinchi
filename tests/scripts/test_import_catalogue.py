"""The catalogue importer's contract: map what the taxonomy knows, never guess.

Each test pins one rule that a "helpful" fallback would silently break — the
unmapped genre that gets mapped to the closest thing, or the unknown media type
that becomes `film`. C-468 makes both of those wrong.
"""

from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "import_catalogue.py"
FIELDS = [
    "qid", "title_en", "media_types", "release_dates", "genre_qids", "genres_en",
    "language_qids", "languages_en", "country_qids", "countries_en",
    "runtime_minutes", "director_qids", "directors_en", "cast_member_qids",
    "cast_members_en", "voice_actor_qids", "voice_actors_en", "based_on_qids",
    "based_on_titles_en", "series_qids", "series_titles_en", "source",
    "license", "snapshot_date",
]


@pytest.fixture(scope="module")
def importer():
    spec = importlib.util.spec_from_file_location("bbchi_import", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_seed(path: Path, rows: list[dict]) -> Path:
    filled = []
    for row in rows:
        complete = {field: "" for field in FIELDS}
        complete.update(row)
        filled.append(complete)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(filled)
    return path


def test_maps_a_plain_film(importer) -> None:
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q1", "title_en": "A Film",
         "media_types": "film", "release_dates": "1999-05-01",
         "genres_en": "drama film|thriller film", "runtime_minutes": "120"},
        {}, importer.Review(),
    )
    assert record["content_type"] == "film"
    assert record["release_year"] == 1999
    assert record["runtime_minutes"] == 120
    assert [g["key"] for g in record["genres"]] == ["drama", "thriller"]


def test_animation_wins_over_its_parent_film(importer) -> None:
    """`film|animated film` is one work; the specific type must win."""
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q2", "title_en": "Toon",
         "media_types": "film|animated film"},
        {}, importer.Review(),
    )
    assert record["content_type"] == "animation"
    assert record["animation_subtype"] == "feature"


def test_unknown_media_type_is_skipped_not_guessed(importer) -> None:
    review = importer.Review()
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q3", "title_en": "Podcast",
         "media_types": "podcast"},
        {}, review,
    )
    assert record is None
    assert review.media["podcast"] == 1


def test_unmapped_genre_goes_to_review_and_is_dropped(importer) -> None:
    review = importer.Review()
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q4", "title_en": "Soap",
         "media_types": "television_series", "genres_en": "soap opera|drama"},
        {}, review,
    )
    assert [g["key"] for g in record["genres"]] == ["drama"]
    assert review.genres["soap opera"] == 1


def test_audience_labels_are_not_genres(importer) -> None:
    """`Shounen` is an audience facet; promoting it would change the taxonomy."""
    review = importer.Review()
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q5", "title_en": "Anime",
         "media_types": "anime_television_series", "genres_en": "Action|Shounen"},
        {}, review,
    )
    assert [g["key"] for g in record["genres"]] == ["action"]
    assert review.genres["Shounen"] == 1


def test_intensity_is_never_invented(importer) -> None:
    """Wikidata states presence only, so every intensity must stay null."""
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q6", "title_en": "x",
         "media_types": "film", "genres_en": "drama"},
        {}, importer.Review(),
    )
    assert record["genres"][0]["intensity"] is None


def test_age_band_is_never_inferred(importer) -> None:
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q7", "title_en": "y",
         "media_types": "film"},
        {}, importer.Review(),
    )
    assert record["age_band"] is None


def test_voice_actors_join_cast(importer) -> None:
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q8", "title_en": "z",
         "media_types": "anime_film", "cast_member_qids": "Q10",
         "voice_actor_qids": "Q11|Q12"},
        {}, importer.Review(),
    )
    assert record["cast"] == ["Q10", "Q11", "Q12"]


def test_release_year_rejects_impossible_values(importer) -> None:
    assert importer.first_year("+2015-00-00") == 2015
    assert importer.first_year("1850-01-01") is None     # before film existed
    assert importer.first_year("") is None


def test_end_to_end_writes_sorted_json_and_review(tmp_path: Path, importer) -> None:
    seed = write_seed(tmp_path / "seed.csv", [
        {"qid": "Q20", "title_en": "B", "media_types": "film"},
        {"qid": "Q10", "title_en": "A", "media_types": "film", "genres_en": "nope"},
        {"qid": "Q30", "title_en": "C", "media_types": "podcast"},
    ])
    out = tmp_path / "catalogue.json"
    review = tmp_path / "review"
    assert importer.main(["--seed", str(seed), "--out", str(out),
                          "--review-dir", str(review)]) == 0

    records = json.loads(out.read_text(encoding="utf-8"))
    assert [r["id"] for r in records] == ["Q10", "Q20"]     # sorted, Q30 dropped
    rows = list(csv.DictReader((review / "catalogue_unmapped.csv").open(encoding="utf-8")))
    assert {row["value"] for row in rows} == {"nope", "podcast"}
