"""Offline enrichment and reviewed-apply contract tests."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from scripts import apply_enrichment, enrich_metadata, enrich_wikidata


def test_discovery_is_unbounded_and_covers_requested_identifiers():
    query = enrich_wikidata.discovery_query()
    assert "LIMIT" not in query
    for prop in ("P345", "P14449", "P4086", "P8729"):
        assert prop in query
    assert "LIMIT 200" in enrich_wikidata.discovery_query(200)


def test_collector_resolves_transitive_media_classes():
    from google_drive import collect_wikidata_seed

    query = collect_wikidata_seed.class_query(["Q1"])
    assert "wdt:P31/wdt:P279*" in query
    assert "wd:Q11424" in query


def test_persian_text_and_age_candidates_use_choose_record():
    text = enrich_wikidata.text_from_bindings([
        {"item": {"value": "http://www.wikidata.org/entity/Q1"},
         "labelFa": {"value": "نام فارسی"}, "descriptionFa": {"value": "توصیف"}},
    ])
    assert text["Q1"]["title_fa"] == "نام فارسی"
    ages = enrich_wikidata.age_records_from_bindings([
        {"item": {"value": "http://www.wikidata.org/entity/Q1"},
         "property": {"value": "http://www.wikidata.org/prop/direct/P1657"},
         "rating": {"value": "http://www.wikidata.org/entity/Q18665330"},
         "ratingLabel": {"value": "G"}},
    ], "2026-12-18T00:00:00+00:00")
    chosen = enrich_wikidata.choose_age_band(ages["Q1"])
    assert chosen["band"] == "0+"
    assert chosen["numeric_age"] == 0


@pytest.mark.parametrize(
    "prop,label,expected",
    [
        ("P1657", "G", "0+"),
        ("P2629", "BBFC 12A", "12+"),
        ("P1981", "FSK 16", "16+"),
        ("P2756", "PG12", "12+"),
        ("P3156", "M", "12+"),
        ("P3650", "청소년 관람불가", "18+"),
    ],
)
def test_all_requested_rating_properties_reach_choose_record(prop, label, expected):
    records = enrich_wikidata.age_records_from_bindings([
        {"item": {"value": "http://www.wikidata.org/entity/Q1"},
         "property": {"value": f"http://www.wikidata.org/prop/direct/{prop}"},
         "rating": {"value": "http://www.wikidata.org/entity/Q2"},
         "ratingLabel": {"value": label}},
    ], "2026-12-18T00:00:00+00:00")
    chosen = enrich_wikidata.choose_age_band(records["Q1"])
    assert chosen["band"] == expected


def test_dry_run_does_not_touch_catalogue_and_apply_requires_review(tmp_path: Path):
    catalogue_path = tmp_path / "catalogue.json"
    original = [{"id": "t1", "source_id": "Q1", "title_fa": None, "aliases": []}]
    catalogue_path.write_text(json.dumps(original), encoding="utf-8")
    enriched_path = tmp_path / "enriched.csv"
    enriched_path.write_text(
        "qid,title_fa,description_fa,movielens_ids,age_rating_candidates_json,snapshot_date\n"
        "Q1,فارسی,توصیف,10,[],2026-12-18\n", encoding="utf-8"
    )
    review_path = tmp_path / "review.csv"
    assert enrich_metadata.main([
        "--dry-run", "--catalogue", str(catalogue_path), "--enrichment", str(enriched_path),
        "--out", str(review_path), "--lock", str(tmp_path / "import.lock"),
    ]) == 0
    assert json.loads(catalogue_path.read_text(encoding="utf-8")) == original
    rows = list(csv.DictReader(review_path.open(encoding="utf-8-sig")))
    assert rows and all(row["decision"] == "" for row in rows)
    assert "training_source_allowed" not in rows[0]
    for row in rows:
        row["decision"] = "accept"
        row["reviewed_by"] = "reviewer"
        row["reviewed_at"] = "2026-12-18T00:00:00Z"
    with review_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    assert apply_enrichment.main([
        "--catalogue", str(catalogue_path), "--review", str(review_path),
        "--audit", str(tmp_path / "audit.csv"),
    ]) == 0
    updated = json.loads(catalogue_path.read_text(encoding="utf-8"))[0]
    assert updated["title_fa"] == "فارسی"
    assert updated["synopsis_fa"] == "توصیف"
    assert updated["movielens_id"] == "10"
    with (tmp_path / "audit.csv").open(encoding="utf-8-sig", newline="") as handle:
        assert "training_source_allowed" not in (csv.DictReader(handle).fieldnames or [])


def _accepted_row(**overrides):
    row = {
        "title_id": "t1", "field": "title_fa", "current_value": "old",
        "proposed_value": "new", "status": "new", "decision": "accept",
        "reviewed_by": "r", "reviewed_at": "2026-12-18T00:00:00Z",
        "source_version_or_fetched_at": "2026-12-18",
    }
    row.update(overrides)
    return row


def test_duplicate_is_not_counted_as_an_applied_change():
    catalogue = [{"id": "t1", "title_fa": "old"}]
    row = _accepted_row(status="duplicate", proposed_value="old")
    updated, audit = apply_enrichment.apply_review(catalogue, [row])
    assert updated == catalogue
    assert len(audit) == 1
    assert audit[0]["applied"] == "false"
    assert audit[0]["reason"] == "already_duplicate"


def test_alias_conflict_and_stale_scalar_are_rejected_atomically():
    catalogue = [{
        "id": "t1", "title_fa": "old",
        "aliases": [{"source": "movielens", "source_id": "10"}],
    }]
    rows = [
        _accepted_row(field="movielens_id", current_value="10", proposed_value="11"),
        _accepted_row(field="title_fa", current_value="wrong", proposed_value="new"),
    ]
    updated, audit = apply_enrichment.apply_review(catalogue, rows)
    assert updated == catalogue
    assert all(row["applied"] == "false" for row in audit)
    assert any("alias_conflict" in row["reason"] for row in audit)
    assert any("stale_review" in row["reason"] for row in audit)


def test_two_accepted_values_for_one_field_are_not_last_write_wins():
    catalogue = [{"id": "t1", "title_fa": "old"}]
    rows = [
        _accepted_row(proposed_value="one"),
        _accepted_row(proposed_value="two"),
    ]
    updated, audit = apply_enrichment.apply_review(catalogue, rows)
    assert updated == catalogue
    assert all("multiple_accepted_values" in row["reason"] for row in audit)


def test_apply_cli_refuses_to_race_an_import_lock(tmp_path: Path):
    import fcntl

    catalogue_path = tmp_path / "catalogue.json"
    catalogue_path.write_text(json.dumps([{"id": "t1", "title_fa": "old"}]), encoding="utf-8")
    review_path = tmp_path / "review.csv"
    row = _accepted_row()
    with review_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(row))
        writer.writeheader()
        writer.writerow(row)
    lock_path = tmp_path / "import.lock"
    with lock_path.open("a+") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert apply_enrichment.main([
            "--catalogue", str(catalogue_path), "--review", str(review_path),
            "--lock", str(lock_path), "--audit", str(tmp_path / "audit.csv"),
        ]) == 1
    assert json.loads(catalogue_path.read_text(encoding="utf-8"))[0]["title_fa"] == "old"


def test_conflict_and_missing_review_metadata_are_not_applied():
    catalogue = [{"id": "t1", "title_fa": "old"}]
    rows = [{
        "title_id": "t1", "field": "title_fa", "current_value": "old",
        "proposed_value": "new", "status": "conflict", "decision": "accept",
        "reviewed_by": "r", "reviewed_at": "now",
    }]
    updated, audit = apply_enrichment.apply_review(catalogue, rows)
    assert updated == catalogue
    assert audit[0]["applied"] == "false"
    rows[0]["status"] = "new"
    rows[0]["reviewed_by"] = ""
    updated, audit = apply_enrichment.apply_review(catalogue, rows)
    assert updated == catalogue
    assert audit[0]["reason"] == "review_metadata_required"
