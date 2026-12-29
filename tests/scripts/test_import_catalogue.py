"""The catalogue importer's contract: map what the taxonomy knows, never guess.

Each test pins one rule that a "helpful" fallback would silently break — the
unmapped genre that gets mapped to the closest thing, or the unknown media type
that becomes `film`. C-468 makes both of those wrong.
"""

from __future__ import annotations

import csv
import importlib.util
import json
import uuid
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "import_catalogue.py"
FIELDS = [
    "qid", "title_en", "title_fa", "description_en", "description_fa", "media_types", "release_dates", "genre_qids", "genres_en",
    "language_qids", "languages_en", "country_qids", "countries_en",
    "runtime_minutes", "director_qids", "directors_en", "cast_member_qids",
    "cast_members_en", "voice_actor_qids", "voice_actors_en", "based_on_qids",
    "based_on_titles_en", "series_qids", "series_titles_en", "source",
    "license", "snapshot_date", "imdb_ids", "tmdb_ids",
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


def test_external_ids_are_preserved_for_the_training_crosswalk(importer) -> None:
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q100", "title_en": "A Film",
         "media_types": "film", "imdb_ids": "tt0123456", "tmdb_ids": "456"},
        {}, importer.Review(),
    )
    assert record["imdb_ids"] == ["tt0123456"]
    assert record["tmdb_ids"] == ["456"]


def test_movie_lens_provenance_distinguishes_raw_and_reviewed_ids(importer) -> None:
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q100", "title_en": "A Film",
         "media_types": "film", "movielens_ids": "10", "movielens_id": "11"},
        {}, importer.Review(),
    )
    aliases = {
        (alias["source"], alias["source_id"]): alias
        for alias in record["aliases"]
    }
    assert aliases[("movielens", "10")]["match_method"] == "unreviewed"
    assert aliases[("movielens", "11")]["match_method"] == "reviewed"


def test_multiple_native_media_types_go_to_review(importer) -> None:
    """C-468 forbids precedence: ``film|animated film`` is ambiguous source data."""
    review = importer.Review()
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q2", "title_en": "Toon",
         "media_types": "film|animated film"},
        {}, review,
    )
    assert record is None
    assert review.media["film|animated_film"] == 1
    assert review.media_details[0]["reason"] == "multiple native media types"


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


def test_genre_matched_by_qid_beats_an_unknown_label(importer) -> None:
    """The QID is the stable key; a renamed label upstream must not lose it."""
    review = importer.Review()
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q11", "title_en": "Renamed",
         "media_types": "film", "genre_qids": "Q471839",
         "genres_en": "science-fiction film"},   # new spelling, absent from the map
        {}, review,
    )
    assert [g["key"] for g in record["genres"]] == ["science_fiction"]
    assert dict(review.genres) == {}


def test_film_medium_qid_is_a_known_non_genre(importer) -> None:
    """`Q11424` is the film medium. Dropping it is a decision, not a failure."""
    review = importer.Review()
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q12", "title_en": "Medium",
         "media_types": "film", "genre_qids": "Q11424", "genres_en": "film"},
        {}, review,
    )
    assert record["genres"] == []
    assert dict(review.genres) == {}


def test_every_mapped_genre_qid_is_an_approved_key(importer) -> None:
    """No QID may point at a key outside the 18-genre vocabulary."""
    for qid, key in importer.WIKIDATA_GENRE_QIDS.items():
        if key is None:
            continue
        assert key in importer.genre_taxonomy.GENRES, f"{qid} -> {key}"


def test_every_mapped_label_is_an_approved_key(importer) -> None:
    for label, key in importer.WIKIDATA_GENRE_MAP.items():
        assert key in importer.genre_taxonomy.GENRES, f"{label} -> {key}"


def test_parallel_lists_stay_aligned(importer) -> None:
    """Two genres, two QIDs: each must resolve to its own key."""
    review = importer.Review()
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q13", "title_en": "Pair",
         "media_types": "film", "genre_qids": "Q130232|Q157443",
         "genres_en": "drama film|comedy film"},
        {}, review,
    )
    assert [g["key"] for g in record["genres"]] == ["drama", "comedy"]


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


def test_canonical_ids_are_deterministic_uuid5_and_qids_are_aliases(importer) -> None:
    expected = str(uuid.uuid5(uuid.NAMESPACE_URL, "urn:wikidata:Q42"))
    first = importer.qids_to_ids(["Q42"], {"Q42": "A display label"}, {})
    second = importer.qids_to_ids(["Q42"], {"Q42": "A renamed label"}, {})
    assert first == [expected]
    assert second == first
    assert uuid.UUID(first[0]).version == 5
    assert first[0] != "Q42"

    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q42", "title_en": "A Film",
         "media_types": "film"},
        {}, importer.Review(),
    )
    assert record["id"] == expected
    assert record["source_id"] == "Q42"
    assert record["aliases"] == [{
        "source": "wikidata", "source_id": "Q42", "match_method": "exact_id",
    }]


def test_legacy_random_id_map_is_migrated_to_uuid5(importer) -> None:
    legacy = str(uuid.uuid4())
    id_map = {"Q42": legacy}
    assert importer.qids_to_ids(["Q42"], {}, id_map) == [
        str(uuid.uuid5(uuid.NAMESPACE_URL, "urn:wikidata:Q42"))
    ]
    assert id_map["Q42"] != legacy
    assert uuid.UUID(id_map["Q42"]).version == 5


def test_voice_actors_have_canonical_ids_and_distinct_roles(importer) -> None:
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q8", "title_en": "z",
         "media_types": "anime_film", "cast_member_qids": "Q10",
         "voice_actor_qids": "Q11|Q12"},
        {}, importer.Review(),
    )
    assert len(record["cast"]) == 3
    assert all(importer._is_uuid(value) for value in record["cast"])
    assert record["cast_member_qids"] == ["Q10"]
    assert record["voice_actor_qids"] == ["Q11", "Q12"]
    assert record["actor_ids"] == record["cast"][:1]
    assert record["voice_actor_ids"] == record["cast"][1:]


def test_persian_person_labels_are_not_replaced_by_english(importer) -> None:
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q8", "title_en": "z", "title_fa": "فارسی",
         "media_types": "film", "director_qids": "Q10"},
        {"Q10": "Director"}, importer.Review(), persian_labels={"Q10": "کارگردان"},
    )
    assert record["title_fa"] == "فارسی"
    assert record["person_aliases"][0]["name_en"] == "Director"
    assert record["person_aliases"][0]["name_fa"] == "کارگردان"


def test_title_and_synopsis_labels_come_from_the_labels_file(tmp_path: Path, importer) -> None:
    seed = write_seed(tmp_path / "seed.csv", [
        {"qid": "Q42", "media_types": "film"},
    ])
    labels = tmp_path / "labels.csv"
    with labels.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "qid", "label_en", "label_fa", "description_en", "description_fa",
        ])
        writer.writeheader()
        writer.writerow({
            "qid": "Q42", "label_en": "English title", "label_fa": "عنوان فارسی",
            "description_en": "English synopsis", "description_fa": "خلاصه فارسی",
        })
    out = tmp_path / "catalogue.json"
    assert importer.main([
        "--seed", str(seed), "--labels", str(labels), "--out", str(out),
        "--review-dir", str(tmp_path / "review"), "--lock", str(tmp_path / "import.lock"),
    ]) == 0
    (record,) = json.loads(out.read_text(encoding="utf-8"))
    assert record["title_en"] == "English title"
    assert record["title_fa"] == "عنوان فارسی"
    assert record["synopsis_en"] == "English synopsis"
    assert record["synopsis_fa"] == "خلاصه فارسی"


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
    assert [r["source_id"] for r in records] == ["Q10", "Q20"]  # Q30 dropped
    assert all(importer._is_uuid(record["id"]) for record in records)
    assert all(uuid.UUID(record["id"]).version == 5 for record in records)
    assert all(record["id"] == importer.canonical_id(record["source_id"])
               for record in records)
    assert all(record["aliases"][0]["source_id"] == record["source_id"]
               for record in records)
    id_map = json.loads((tmp_path / "id_map.json").read_text(encoding="utf-8"))
    assert all(uuid.UUID(value).version == 5 for value in id_map.values())
    # A rerun reuses the persisted canonical IDs instead of reallocating them.
    first_ids = {record["source_id"]: record["id"] for record in records}
    assert importer.main(["--seed", str(seed), "--out", str(out),
                          "--review-dir", str(review)]) == 0
    second = json.loads(out.read_text(encoding="utf-8"))
    assert {record["source_id"]: record["id"] for record in second} == first_ids
    rows = list(csv.DictReader((review / "catalogue_unmapped.csv").open(encoding="utf-8")))
    assert {row["value"] for row in rows} == {"nope", "podcast"}


def test_curated_movielens_alias_is_reviewed_but_plural_stays_unreviewed(importer) -> None:
    review = importer.Review()
    record = importer.build_record(
        {
            **{field: "" for field in FIELDS},
            "qid": "Q10", "title_en": "Film", "media_types": "film",
            "movielens_id": "10", "movielens_ids": "10|11",
        },
        {}, review,
    )
    aliases = [
        alias for alias in record["aliases"] if alias.get("source") == "movielens"
    ]
    assert {(alias["source_id"], alias["match_method"]) for alias in aliases} == {
        ("10", "reviewed"), ("10", "unreviewed"), ("11", "unreviewed"),
    }
    from scripts.prepare_movielens import reviewed_movielens_ids

    assert reviewed_movielens_ids(record) == {"10"}
    # The dedicated singular field is also accepted by the output schema.
    assert record["movielens_id"] == "10"


def test_cli_refuses_to_write_when_import_lock_is_held(tmp_path: Path, importer) -> None:
    import fcntl

    seed = write_seed(tmp_path / "seed.csv", [
        {"qid": "Q10", "title_en": "A", "media_types": "film"},
    ])
    out = tmp_path / "catalogue.json"
    out.write_text("unchanged", encoding="utf-8")
    lock_path = tmp_path / "import.lock"
    with lock_path.open("a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert importer.main([
            "--seed", str(seed), "--out", str(out),
            "--review-dir", str(tmp_path / "review"), "--lock", str(lock_path),
        ]) == 1
    assert out.read_text(encoding="utf-8") == "unchanged"


def test_empty_review_is_still_written_for_wizard_copyback(tmp_path: Path, importer) -> None:
    seed = write_seed(tmp_path / "seed.csv", [
        {"qid": "Q10", "title_en": "A", "media_types": "film"},
    ])
    out = tmp_path / "catalogue.json"
    review = tmp_path / "review"
    assert importer.main(["--seed", str(seed), "--out", str(out),
                          "--review-dir", str(review)]) == 0
    with (review / "catalogue_unmapped.csv").open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == ["kind", "value", "titles"]
        assert list(reader) == []


def test_a_dropped_label_does_not_shift_the_next_genre(importer) -> None:
    """The collector omits empty labels, so index-matching the two cells lies.

    `genre_qids = Q1|Q2` with `genres_en = drama` (only one of the two resolved
    upstream) used to attach "drama" to whatever sat at the same *position*.
    With one missing label every later genre slides left onto the wrong QID.
    """
    review = importer.Review()
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q20", "title_en": "Shifted",
         "media_types": "film",
         "genre_qids": "Q130232|Q9999999",         # drama, then an unknown QID
         "genres_en": "drama"},                    # that QID's label was dropped
        {}, review,
    )
    # Drama comes from its QID, so it survives; the count mismatch is reported
    # instead of being used to place the label somewhere.
    assert [g["key"] for g in record["genres"]] == ["drama"]


def test_a_label_rescues_an_unknown_qid_when_the_counts_agree(importer) -> None:
    """One unknown QID and one label is unambiguous: the label is the answer."""
    review = importer.Review()
    record = importer.build_record(
        {**{f: "" for f in FIELDS}, "qid": "Q21", "title_en": "Rescued",
         "media_types": "film", "genre_qids": "Q9999998|Q9999999",
         "genres_en": "drama|thriller film"},
        {}, review,
    )
    assert [g["key"] for g in record["genres"]] == ["drama", "thriller"]
    assert review.genres["Q9999999"] == 1
