"""The catalogue loader's payload contract.

The Cypher itself needs a live Neo4j, but everything that can silently
mis-shape the graph is pure Python and is pinned here: the label that decides
whether a title is a film, series or animation; the fallback flag that drives
the age gate; and the genre *layer*, which routes a link to `HAS_GENRE`,
`HAS_SUBGENRE` or `HAS_AUDIENCE`.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "load_catalogue.py"


@pytest.fixture(scope="module")
def loader():
    spec = importlib.util.spec_from_file_location("bbchi_load", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def base_record(**overrides):
    record = {
        "id": "Q1",
        "title_en": "Thing",
        "title_original": "Thing",
        "title_fa": None,
        "content_type": "film",
        "animation_subtype": None,
        "release_year": 2001,
        "runtime_minutes": 100,
        "genres": [{"key": "drama", "intensity": None, "layer": "genre"}],
        "moods": [{"key": "dark", "intensity": 7}],
        "age_band": "12+",
        "directors": ["Q10"],
        "cast": ["Q11", "Q12"],
    }
    record.update(overrides)
    return record


def test_payload_keeps_every_property_the_repository_projects(loader) -> None:
    (row,) = loader.load_payload([base_record()])
    for key in ("id", "title_fa", "title_original", "title_en", "content_type",
                "animation_subtype", "release_year", "runtime_minutes",
                "synopsis_fa", "season_count", "episode_count", "age_band",
                "age_numeric", "age_is_fallback"):
        assert key in row, f"{key} is projected by repository.py"

def test_aliases_materialize_scalar_and_plural_external_ids(loader) -> None:
    (row,) = loader.load_payload([base_record(
        source_id="Q1",
        aliases=[{"source": "wikidata", "source_id": "Q1"}],
        movielens_id="10",
        movielens_ids=["11", "10", ""],
        tvmaze_ids=["82", "83"],
        imdb_ids=["tt0000001"],
        tmdb_ids=["100"],
    )])
    aliases = {(item["source"], item["source_id"]) for item in row["aliases"]}
    assert aliases == {
        ("wikidata", "Q1"), ("movielens", "10"), ("movielens", "11"),
        ("tvmaze", "82"), ("tvmaze", "83"),
        ("imdb", "tt0000001"), ("tmdb", "100"),
    }
    assert len(row["aliases"]) == len(aliases)


def test_missing_age_band_marks_the_row_as_fallback(loader) -> None:
    """`age_is_fallback` is what the UI reads to show the warning sentence."""
    (row,) = loader.load_payload([base_record(age_band=None)])
    assert row["age_is_fallback"] is True
    (row,) = loader.load_payload([base_record(age_band="16+")])
    assert row["age_is_fallback"] is False


def test_genre_layer_is_preserved(loader) -> None:
    """Layer decides the relationship type; losing it mislabels an audience tag."""
    (row,) = loader.load_payload([base_record(genres=[
        {"key": "drama", "layer": "genre"},
        {"key": "mecha", "layer": "subgenre"},
        {"key": "shounen", "layer": "audience"},
    ])])
    assert [g["layer"] for g in row["genres"]] == ["genre", "subgenre", "audience"]


def test_genre_layer_defaults_to_genre(loader) -> None:
    (row,) = loader.load_payload([base_record(genres=[{"key": "drama"}])])
    assert row["genres"][0]["layer"] == "genre"


def test_unnamed_genres_are_dropped_not_written_empty(loader) -> None:
    (row,) = loader.load_payload([base_record(genres=[
        {"key": "drama"}, {"key": ""}, {"intensity": 5},
    ])])
    assert [g["key"] for g in row["genres"]] == ["drama"]


def test_empty_people_lists_are_dropped(loader) -> None:
    (row,) = loader.load_payload([base_record(directors=["", None], cast=[])])
    assert row["directors"] == []
    assert row["cast"] == []


def test_title_original_falls_back_to_english(loader) -> None:
    """`title_original` is required for display; the seed only has one label."""
    (row,) = loader.load_payload([base_record(title_original=None,
                                              title_en="Fallback")])
    assert row["title_original"] == "Fallback"


def test_content_type_defaults_to_film(loader) -> None:
    (row,) = loader.load_payload([base_record(content_type=None)])
    assert row["content_type"] == "film"


def test_moods_keep_intensity_and_drop_nameless(loader) -> None:
    (row,) = loader.load_payload([base_record(moods=[
        {"key": "dark", "intensity": 7}, {"intensity": 3},
    ])])
    assert row["moods"] == [{"key": "dark", "intensity": 7, "confidence": None}]


def test_loader_and_repository_share_taxonomy_and_credit_contract(loader, monkeypatch) -> None:
    """The write queries must use the same graph vocabulary as API reads."""
    from apps.api.catalog import repository

    captured = {}

    def capture_query(query, **params):
        captured["query"] = query
        return []

    monkeypatch.setattr(repository, "_run", capture_query)
    repository.get_title("00000000-0000-0000-0000-000000000000")
    read_query = captured["query"]
    assert "HAS_GENRE|HAS_SUBGENRE|HAS_AUDIENCE" in read_query
    assert "DIRECTED|ACTED_IN|VOICE_ACTED_IN" in read_query
    assert "MERGE (node:Genre {key: g.key})" in loader.GENRE_QUERY
    assert "MERGE (node:Subgenre {key: g.key})" in loader.SUBGENRE_QUERY
    assert "MERGE (node:Audience {key: g.key})" in loader.AUDIENCE_QUERY
    assert "MERGE (t)-[r:DIRECTED]->(p)" in loader.DIRECTOR_QUERY
    assert "MERGE (t)-[r:ACTED_IN]->(p)" in loader.CAST_QUERY
    assert "MERGE (t)-[r:VOICE_ACTED_IN]->(p)" in loader.VOICE_QUERY


@pytest.mark.parametrize("label", ["Film", "Series", "Animation"])
def test_type_label_filter_precedes_set(loader, label: str) -> None:
    """A mismatched type must not receive a label before its WHERE filter."""
    query = loader.TYPE_LABEL_QUERIES[label]
    assert f"SET t:{label}" in query
    assert query.index("WHERE row.content_type") < query.index(f"SET t:{label}")


def test_dry_run_writes_nothing(tmp_path: Path, loader, capsys) -> None:
    catalogue = tmp_path / "cat.json"
    catalogue.write_text(json.dumps([base_record()]), encoding="utf-8")
    assert loader.main(["--catalogue", str(catalogue), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "nothing was written" in out
    assert "catalogue: 1 titles" in out


def test_missing_catalogue_is_a_clean_error(tmp_path: Path, loader, capsys) -> None:
    assert loader.main(["--catalogue", str(tmp_path / "nope.json")]) == 1
    assert "not found" in capsys.readouterr().err


def test_non_array_catalogue_is_rejected(tmp_path: Path, loader) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"id": "Q1"}), encoding="utf-8")
    assert loader.main(["--catalogue", str(bad)]) == 1
