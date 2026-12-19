#!/usr/bin/env python3
"""Collect a reproducible Wikidata CC0 seed for the media recommender.

Discovery covers every exact media-class work carrying P345, P14449, P4086 or
P8729; there is no default 200-item/random sample.  The optional ``--max-items``
flag is only an explicit operator/test cap.  Persian and English labels and
 descriptions are retained, and the six requested rating properties are saved
as review candidates rather than treated as automatic age approvals.

Run as a script (network access is needed only when this command is invoked):
    python google_drive/collect_wikidata_seed.py
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from enrich_wikidata import (  # noqa: E402
    AGE_PROPERTIES,
    BATCH_SIZE,
    EXTERNAL_PROPERTIES,
    age_records_from_bindings,
    discovery_query,
    enrich_rows,
    external_from_bindings,
    external_query,
    age_query,
    qid,
    run_query,
    text_from_bindings,
    text_query,
    values_block,
)

OUT = ROOT / "datasets/raw/wikidata/catalog_seed.csv"
ENTITY_LABELS_OUT = OUT.parent / "entity_labels.csv"
CLASSES = {
    "Q11424": "film",
    "Q24862": "short_film",
    "Q506240": "television_film",
    "Q202866": "animated_film",
    "Q5398426": "television_series",
    "Q117467246": "animated_series",
    "Q1259759": "miniseries",
    "Q20650540": "anime_film",
    "Q63952888": "anime_television_series",
}
RELATION_PROPERTIES = {
    "P57": "director_qids",
    "P161": "cast_member_qids",
    "P725": "voice_actor_qids",
    "P144": "based_on_qids",
    "P179": "series_qids",
}
CORE_PROPERTIES = {
    "P31": "class_qids",
    "P577": "release_dates",
    "P136": "genre_qids",
    "P364": "language_qids",
    "P495": "country_qids",
    "P2047": "runtime_minutes",
    **RELATION_PROPERTIES,
}


def property_query(batch: list[str]) -> str:
    properties = " ".join(f"wdt:{prop}" for prop in CORE_PROPERTIES)
    return f"""SELECT ?item ?property ?value WHERE {{
      VALUES ?item {{ {values_block(batch)} }}
      VALUES ?property {{ {properties} }}
      ?item ?property ?value .
    }}"""


def class_query(batch: list[str]) -> str:
    """Resolve direct and transitive P31 classes to the approved media types."""
    classes = " ".join(f"wd:{value}" for value in CLASSES)
    return f"""SELECT DISTINCT ?item ?class WHERE {{
      VALUES ?item {{ {values_block(batch)} }}
      VALUES ?class {{ {classes} }}
      ?item wdt:P31/wdt:P279* ?class .
    }}"""


def labels_query(batch: list[str]) -> str:
    return f"""SELECT ?entity ?labelEn ?labelFa ?descriptionEn ?descriptionFa WHERE {{
      VALUES ?entity {{ {values_block(batch)} }}
      OPTIONAL {{ ?entity rdfs:label ?labelEn . FILTER(LANG(?labelEn) = 'en') }}
      OPTIONAL {{ ?entity rdfs:label ?labelFa . FILTER(LANG(?labelFa) = 'fa') }}
      OPTIONAL {{ ?entity schema:description ?descriptionEn . FILTER(LANG(?descriptionEn) = 'en') }}
      OPTIONAL {{ ?entity schema:description ?descriptionFa . FILTER(LANG(?descriptionFa) = 'fa') }}
    }}"""


def _value(binding: dict, key: str) -> str:
    return str(binding.get(key, {}).get("value", ""))


def _property(binding: dict) -> str:
    return _value(binding, "property").rsplit("/", 1)[-1].rsplit("#", 1)[-1]


def _entity_value(value: str) -> str:
    value = qid(value)
    return value if value.startswith("Q") and value[1:].isdigit() else ""


def collect(*, max_items: int | None = None, batch_size: int = BATCH_SIZE,
            snapshot_date: str | None = None, session=None) -> tuple[list[dict], list[dict]]:
    """Fetch and normalize a seed; all network calls are inside this function."""
    bindings = run_query(discovery_query(max_items), session=session)
    item_ids = sorted({qid(_value(binding, "item")) for binding in bindings})
    rows: dict[str, dict] = {}
    for item in item_ids:
        rows[item] = {
            "qid": item, "title_en": "", "title_fa": "",
            "description_en": "", "description_fa": "",
            "media_types": set(), "release_dates": set(), "runtime_minutes": set(),
            "genre_qids": set(), "language_qids": set(), "country_qids": set(),
            "director_qids": set(), "cast_member_qids": set(),
            "voice_actor_qids": set(), "based_on_qids": set(), "series_qids": set(),
            "imdb_ids": set(), "tmdb_ids": set(), "movielens_ids": set(),
            "myanimelist_ids": set(), "anilist_ids": set(), "tvmaze_ids": set(),
        }

    # Core/relation values are queried separately from labels and external IDs
    # to avoid a cast x genre x country cross-product.
    for start in range(0, len(item_ids), batch_size):
        batch = item_ids[start : start + batch_size]
        for binding in run_query(property_query(batch), session=session):
            item = qid(_value(binding, "item"))
            prop = _property(binding)
            field = CORE_PROPERTIES.get(prop)
            if field is None or item not in rows:
                continue
            value = _value(binding, "value")
            if prop == "P31":
                class_id = _entity_value(value)
                if class_id in CLASSES:
                    rows[item]["media_types"].add(CLASSES[class_id])
            elif prop in {"P577", "P2047"}:
                if value:
                    rows[item][field].add(value)
            else:
                entity = _entity_value(value)
                if entity:
                    rows[item][field].add(entity)
        # Discovery is transitive, so media-type resolution must be transitive
        # too; otherwise a work discovered through an ancestor class is later
        # skipped by the importer for lack of a direct P31 value.
        for binding in run_query(class_query(batch), session=session):
            item = qid(_value(binding, "item"))
            class_id = _entity_value(_value(binding, "class"))
            if item in rows and class_id in CLASSES:
                rows[item]["media_types"].add(CLASSES[class_id])

    fetched_at = datetime.now(timezone.utc).isoformat()
    text: dict[str, dict[str, str]] = {}
    external: dict[str, dict[str, set[str]]] = {}
    ages: dict[str, list[dict]] = {}
    for start in range(0, len(item_ids), batch_size):
        batch = item_ids[start : start + batch_size]
        text.update(text_from_bindings(run_query(text_query(batch), session=session)))
        external.update(external_from_bindings(run_query(external_query(batch), session=session)))
        age_bindings = run_query(age_query(batch), session=session)
        ages.update(age_records_from_bindings(age_bindings, fetched_at))
        for item, values in external.items():
            for field, vals in values.items():
                rows.setdefault(item, {})[field] = vals

    # Resolve labels for linked genres, people, countries, series and rating
    # items.  QID keys remain authoritative when a label is missing.
    entity_ids: set[str] = set()
    for row in rows.values():
        for field in ("genre_qids", "language_qids", "country_qids", "director_qids",
                      "cast_member_qids", "voice_actor_qids", "based_on_qids", "series_qids"):
            entity_ids.update(row[field])
    for records in ages.values():
        entity_ids.update(
            _entity_value(binding_value)
            for record in records
            for binding_value in [record.get("source_id", "")]
            if _entity_value(binding_value)
        )
    entity_labels: dict[str, dict[str, str]] = {}
    for start in range(0, len(sorted(entity_ids)), batch_size):
        batch = sorted(entity_ids)[start : start + batch_size]
        for binding in run_query(labels_query(batch), session=session):
            entity = qid(_value(binding, "entity"))
            entity_labels[entity] = {
                "label_en": _value(binding, "labelEn"),
                "label_fa": _value(binding, "labelFa"),
                "description_en": _value(binding, "descriptionEn"),
                "description_fa": _value(binding, "descriptionFa"),
            }

    # Merge all values into the row shape used by import_catalogue.py.
    output: list[dict] = []
    for item in sorted(rows):
        row = rows[item]
        for field in ("genre_qids", "language_qids", "country_qids", "director_qids",
                      "cast_member_qids", "voice_actor_qids", "based_on_qids", "series_qids"):
            row[field] = "|".join(sorted(row[field]))
        for field in ("release_dates", "runtime_minutes"):
            row[field] = "|".join(sorted(row[field]))
        row["media_types"] = "|".join(sorted(row["media_types"]))
        for field in ("imdb_ids", "tmdb_ids", "movielens_ids", "myanimelist_ids", "anilist_ids", "tvmaze_ids"):
            values = set(row.get(field) or set())
            values.update(external.get(item, {}).get(field, set()))
            row[field] = "|".join(sorted(values))
        for qid_field, label_field in (
            ("genre_qids", "genres_en"), ("language_qids", "languages_en"),
            ("country_qids", "countries_en"), ("director_qids", "directors_en"),
            ("cast_member_qids", "cast_members_en"), ("voice_actor_qids", "voice_actors_en"),
            ("based_on_qids", "based_on_titles_en"), ("series_qids", "series_titles_en"),
        ):
            row[label_field] = "|".join(
                entity_labels.get(value, {}).get("label_en", "")
                for value in row[qid_field].split("|") if value
            )
        row["source"] = "Wikidata"
        row["license"] = "CC0 structured data; verify media assets separately"
        row["snapshot_date"] = snapshot_date or fetched_at[:10]
        output.append(row)

    enriched = enrich_rows(output, text=text, external=external, ages=ages, fetched_at=fetched_at)
    # enrich_rows intentionally adds review fields; retain the original seed
    # fields plus the new Persian/external/age columns.
    entity_output = [
        {
            "qid": entity,
            **entity_labels.get(entity, {}),
            "source": "Wikidata",
            "license": "CC0 structured data; verify media assets separately",
            "snapshot_date": snapshot_date or fetched_at[:10],
        }
        for entity in sorted(entity_labels)
    ]
    return enriched, entity_output


def write_outputs(catalogue_path: Path, labels_path: Path, rows: list[dict], entities: list[dict]) -> None:
    catalogue_path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(rows[0]) if rows else [
        "qid", "title_en", "title_fa", "description_en", "description_fa",
        "media_types", "release_dates", "genre_qids", "genres_en", "language_qids",
        "languages_en", "country_qids", "countries_en", "runtime_minutes", "imdb_ids",
        "tmdb_ids", "movielens_ids", "myanimelist_ids", "anilist_ids", "tvmaze_ids", "director_qids",
        "directors_en", "cast_member_qids", "cast_members_en", "voice_actor_qids",
        "voice_actors_en", "based_on_qids", "based_on_titles_en", "series_qids",
        "series_titles_en", "source", "license", "snapshot_date",
    ]
    with catalogue_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    entity_fields = ["qid", "label_en", "label_fa", "description_en", "description_fa",
                     "source", "license", "snapshot_date"]
    with labels_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=entity_fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(entities)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--labels-out", type=Path, default=ENTITY_LABELS_OUT)
    parser.add_argument("--max-items", type=int, default=None,
                        help="explicit test cap; default discovers all matching works")
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    parser.add_argument("--snapshot-date", default=None)
    args = parser.parse_args(argv)
    rows, entities = collect(
        max_items=args.max_items, batch_size=args.batch_size,
        snapshot_date=args.snapshot_date,
    )
    write_outputs(args.out, args.labels_out, rows, entities)
    print(f"Wrote {len(rows)} unique entities to {args.out}")
    print(f"Wrote {len(entities)} linked entity labels to {args.labels_out}")
    print(f"Persian titles: {sum(bool(row.get('title_fa')) for row in rows)}")
    print("No TMDB/IMDb metadata is used as a training source; no training interactions were collected.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
