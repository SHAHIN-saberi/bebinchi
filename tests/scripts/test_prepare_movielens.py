"""MovieLens rescaling, linear weights, and exact-crosswalk contracts.

MovieLens is a 0.5–5.0 half-star scale.  The converter first applies C-153 and
then the project's linear 0–10 rating map; it must not collapse every
non-neutral rating to a binary ±1 label.
"""

from __future__ import annotations

import csv
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "prepare_movielens.py"


@pytest.fixture(scope="module")
def converter():
    spec = importlib.util.spec_from_file_location("bbchi_ml", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_ratings(path: Path, rows: list[tuple[int, int, float]]) -> Path:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["userId", "movieId", "rating", "timestamp"])
        for user, movie, stars in rows:
            writer.writerow([user, movie, stars, 0])
    return path


def test_five_stars_is_positive(converter) -> None:
    assert converter.project_weight(5.0) == 1.0


def test_half_star_is_negative(converter) -> None:
    assert converter.project_weight(0.5) == -1.0


def test_converted_negative_boundary_is_inclusive(converter) -> None:
    """2.3 stars maps to 4.0, the approved negative cut-off (inclusive)."""
    assert converter.movie_lens_to_ten(2.3) == pytest.approx(4.0)
    assert converter.project_weight(2.3) == pytest.approx(-0.2)


def test_neutral_band_is_dropped(converter) -> None:
    """Converted values strictly between 4 and 6 are neither class."""
    assert converter.project_weight(2.5) is None
    assert converter.project_weight(3.0) is None
    assert converter.project_weight(4.5) == pytest.approx(7 / 9)
    assert converter.project_weight(3.2) == pytest.approx(0.2)  # converted value is 6.0


def test_thresholds_and_linear_scale_are_the_approved_ones(converter) -> None:
    assert converter.POSITIVE_AT == 6.0
    assert converter.NEGATIVE_AT == 4.0
    assert converter.movie_lens_to_ten(0.5) == 0.0
    assert converter.movie_lens_to_ten(5.0) == 10.0
    assert converter.movie_lens_to_ten(2.75) == pytest.approx(5.0)


def test_end_to_end_writes_a_trainable_file(tmp_path: Path, converter) -> None:
    ratings = write_ratings(tmp_path / "ratings.csv", [
        (1, 10, 5.0), (1, 11, 1.0), (1, 12, 2.5),
        (2, 10, 4.0),
    ])
    catalogue = tmp_path / "catalogue.json"
    import json
    catalogue.write_text(json.dumps([
        {"id": "10", "movielens_id": "10"},
        {"id": "11", "movielens_id": "11"},
        {"id": "12", "movielens_id": "12"},
    ]), encoding="utf-8")
    out = tmp_path / "interactions.csv"
    assert converter.main(["--ratings", str(ratings), "--out", str(out),
                           "--catalogue", str(catalogue)]) == 0

    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert {row["user_key"] for row in rows} == {"ml25m:u1", "ml25m:u2"}
    assert {row["user_id"] for row in rows} == {"ml25m:u1", "ml25m:u2"}
    weights = [float(row["weight"]) for row in rows]
    assert len(weights) == 3
    assert any(weight == pytest.approx(1.0) for weight in weights)
    assert any(weight == pytest.approx(-7 / 9) for weight in weights)
    assert any(weight == pytest.approx(5 / 9) for weight in weights)
    # 2.5 stars is neutral and must not appear at all; source values remain
    # available for audit while ``weight`` is the derived linear value.
    assert not any(row["title_id"] == "12" for row in rows)
    assert {row["source"] for row in rows} == {"movielens"}
    assert all(row["ts_utc"].endswith("Z") for row in rows)
    assert {row["value"] for row in rows} == {"5", "1", "4"}


def test_unreviewed_plural_ids_are_not_training_crosswalk_keys(tmp_path: Path, converter) -> None:
    import json

    catalogue = tmp_path / "catalogue.json"
    catalogue.write_text(json.dumps([
        {"id": "Q100", "movielens_ids": ["10", "11"]},
    ]), encoding="utf-8")
    ratings = write_ratings(tmp_path / "r.csv", [(1, 10, 5.0), (2, 11, 1.0)])
    out = tmp_path / "i.csv"
    assert converter.main(["--ratings", str(ratings), "--out", str(out),
                           "--catalogue", str(catalogue)]) == 1
    assert not out.exists()


def test_reviewed_alias_is_an_exact_crosswalk_key(tmp_path: Path, converter) -> None:
    import json

    catalogue = tmp_path / "catalogue.json"
    catalogue.write_text(json.dumps([{
        "id": "Q100",
        "aliases": [
            {"source": "movielens", "source_id": value,
             "match_method": "reviewed", "reviewed_by": "reviewer",
             "reviewed_at": "2026-12-26T00:00:00Z"}
            for value in ("10", "11")
        ],
    }]), encoding="utf-8")
    ratings = write_ratings(tmp_path / "r.csv", [(1, 10, 5.0), (2, 11, 1.0)])
    out = tmp_path / "i.csv"
    assert converter.main(["--ratings", str(ratings), "--out", str(out),
                           "--catalogue", str(catalogue)]) == 0
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert {row["title_id"] for row in rows} == {"Q100"}
    assert len(rows) == 2


def test_raw_movie_ids_are_not_used_without_a_verified_catalogue(tmp_path: Path, converter) -> None:
    ratings = write_ratings(tmp_path / "r.csv", [(1, 10, 5.0)])
    out = tmp_path / "i.csv"
    assert converter.main(["--ratings", str(ratings), "--out", str(out)]) == 1
    assert not out.exists()


def test_duplicate_pairs_are_preserved_for_the_common_collapse(tmp_path: Path, converter) -> None:
    ratings = write_ratings(tmp_path / "r.csv", [(1, 10, 5.0), (1, 10, 5.0)])
    catalogue = tmp_path / "catalogue.json"
    import json
    catalogue.write_text(json.dumps([{"id": "Q10", "movielens_id": "10"}]), encoding="utf-8")
    out = tmp_path / "i.csv"
    converter.main(["--ratings", str(ratings), "--out", str(out),
                    "--catalogue", str(catalogue)])
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    # The converter is the raw derived view, not the per-pair training collapse.
    # three_way_split performs signed summation and clipping exactly once.
    assert len(rows) == 2
    assert {row["weight"] for row in rows} == {"1"}


def test_crosswalk_maps_movie_ids_to_catalogue_qids(tmp_path: Path, converter) -> None:
    import json

    catalogue = tmp_path / "catalogue.json"
    catalogue.write_text(json.dumps([
        {"id": "Q100", "movielens_id": "10"},
    ]), encoding="utf-8")
    ratings = write_ratings(tmp_path / "r.csv", [(1, 10, 5.0), (1, 99, 5.0)])
    out = tmp_path / "i.csv"
    assert converter.main(["--ratings", str(ratings), "--out", str(out),
                           "--catalogue", str(catalogue)]) == 0
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert [row["title_id"] for row in rows] == ["Q100"]


def test_movie_links_crosswalk_maps_only_exact_movielens_ids(tmp_path: Path, converter) -> None:
    import json

    catalogue = tmp_path / "catalogue.json"
    catalogue.write_text(json.dumps([
        {"id": "Q100", "movielens_id": "10", "imdb_ids": ["tt0012345"], "tmdb_ids": ["100"]},
    ]), encoding="utf-8")
    links = tmp_path / "links.csv"
    links.write_text(
        "movieId,imdbId,tmdbId\n10,12345,100\n11,9999999,999\n",
        encoding="utf-8",
    )
    ratings = write_ratings(tmp_path / "ratings.csv", [(1, 10, 5.0), (1, 11, 5.0)])
    out = tmp_path / "interactions.csv"
    assert converter.main([
        "--ratings", str(ratings), "--catalogue", str(catalogue),
        "--links", str(links), "--out", str(out),
    ]) == 0
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert [row["title_id"] for row in rows] == ["Q100"]


def test_imdb_and_tmdb_are_not_crosswalk_fallbacks(tmp_path: Path, converter) -> None:
    import json

    catalogue = tmp_path / "catalogue.json"
    catalogue.write_text(json.dumps([
        {"id": "Q1", "imdb_ids": ["tt0000001"]},
        {"id": "Q2", "tmdb_ids": ["22"]},
    ]), encoding="utf-8")
    links = tmp_path / "links.csv"
    links.write_text("movieId,imdbId,tmdbId\n10,1,22\n", encoding="utf-8")
    crosswalk, conflicts = converter.build_crosswalk(catalogue, links)
    assert crosswalk == {}
    assert conflicts == 0


def test_links_crosswalk_fails_closed_when_no_title_matches(tmp_path: Path, converter) -> None:
    import json

    catalogue = tmp_path / "catalogue.json"
    catalogue.write_text(json.dumps([{"id": "Q1", "imdb_ids": ["tt0000001"]}]), encoding="utf-8")
    links = tmp_path / "links.csv"
    links.write_text("movieId,imdbId,tmdbId\n10,9999999,\n", encoding="utf-8")
    ratings = write_ratings(tmp_path / "ratings.csv", [(1, 10, 5.0)])
    out = tmp_path / "interactions.csv"
    assert converter.main([
        "--ratings", str(ratings), "--catalogue", str(catalogue),
        "--links", str(links), "--out", str(out),
    ]) == 1
    assert not out.exists()


def test_default_is_unlimited_and_output_round_trips_through_adapter(tmp_path: Path, converter) -> None:
    import json

    ratings = write_ratings(tmp_path / "ratings.csv", [
        (1, movie, 5.0 if movie % 2 else 1.0)
        for movie in range(10, 22)
    ])
    catalogue = tmp_path / "catalogue.json"
    catalogue.write_text(json.dumps([
        {"id": f"Q{movie}", "movielens_id": str(movie)}
        for movie in range(10, 22)
    ]), encoding="utf-8")
    out = tmp_path / "interactions.csv"
    assert converter.main([
        "--ratings", str(ratings), "--catalogue", str(catalogue), "--out", str(out),
    ]) == 0
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert len(rows) == 12  # no hidden 20/10 per-user cap

    from apps.api.ml.graph_data import load_interactions
    loaded = load_interactions(out)
    assert len(loaded) == 12
    assert all(row.user_id.startswith("ml25m:u") for row in loaded)
    for source, row in zip(rows, loaded):
        assert row.weight == pytest.approx(float(source["weight"]))
        assert row.rating == pytest.approx(float(source["value"]))


def test_importer_to_converter_round_trip_uses_canonical_title_and_current_weight(
    tmp_path: Path, converter
) -> None:
    import importlib.util
    import json

    importer_path = Path(__file__).resolve().parents[2] / "scripts" / "import_catalogue.py"
    spec = importlib.util.spec_from_file_location("bbchi_import_roundtrip", importer_path)
    importer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(importer)
    record = importer.build_record(
        {
            "qid": "Q100", "title_en": "A Film", "media_types": "film",
            "movielens_id": "10",
        },
        {}, importer.Review(),
    )
    catalogue = tmp_path / "catalogue.json"
    catalogue.write_text(json.dumps([record]), encoding="utf-8")
    ratings = write_ratings(tmp_path / "ratings.csv", [(1, 10, 5.0), (1, 10, 1.0)])
    out = tmp_path / "interactions.csv"
    assert converter.main([
        "--ratings", str(ratings), "--catalogue", str(catalogue), "--out", str(out),
    ]) == 0

    from apps.api.ml.graph_data import load_interactions

    loaded = load_interactions(out)
    assert [row.item_id for row in loaded] == [record["id"], record["id"]]
    assert [row.weight for row in loaded] == [1.0, -7 / 9]
    assert all(row.user_id == "ml25m:u1" for row in loaded)
    assert all(row.timestamp is not None for row in loaded)


def test_ambiguous_movielens_alias_fails_closed(tmp_path: Path, converter) -> None:
    import json

    catalogue = tmp_path / "catalogue.json"
    catalogue.write_text(json.dumps([
        {"id": "Q1", "movielens_id": "10"},
        {"id": "Q2", "movielens_id": "10"},
    ]), encoding="utf-8")
    ratings = write_ratings(tmp_path / "ratings.csv", [(1, 10, 5.0)])
    out = tmp_path / "interactions.csv"
    assert converter.main([
        "--ratings", str(ratings), "--catalogue", str(catalogue), "--out", str(out),
    ]) == 1
    assert not out.exists()
