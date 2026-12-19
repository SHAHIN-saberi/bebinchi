#!/usr/bin/env python3
"""Enrich the local Wikidata seed with Persian text and rating candidates.

The network path is opt-in.  Given an existing ``catalog_seed.csv`` the CLI is
offline and deterministic; ``--fetch`` additionally queries Wikidata for the
same QIDs.  Discovery for a fresh seed uses every work carrying P345, P14449,
P4086 or P8729, not the old random 200-per-class sample.

Only structured Wikidata facts are fetched here.  IMDb/TMDB identifiers may be
used as exact identity evidence, but no IMDb/TMDB metadata is downloaded or
used as an ML training source.  Age values are proposals for the review CSV;
unmapped labels are never silently converted to a numeric age.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Mapping

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from apps.api.catalog.taxonomy.age import band_for_age, choose_record  # noqa: E402
DEFAULT_SEED = ROOT / "datasets/raw/wikidata/catalog_seed.csv"
ENDPOINT = "https://query.wikidata.org/sparql"
USER_AGENT = "Bebinchi/1.0 (academic project; Wikidata CC0 structured data)"
BATCH_SIZE = 100
AGE_PROPERTIES = {
    "P1657": ("MPA", "US"),
    "P2629": ("BBFC", "GB"),
    "P1981": ("FSK", "DE"),
    "P2756": ("EIRIN", "JP"),
    "P3156": ("ACB", "AU"),
    "P3650": ("JMK", "KR"),
}
EXTERNAL_PROPERTIES = {
    "P345": "imdb_ids",
    "P14449": "movielens_ids",
    "P4086": "myanimelist_ids",
    "P8729": "anilist_ids",
}

# These are explicit crosswalk candidates, not newly inferred legal ages.
# FSK/JMK rows remain review-only because they are outside the five approved
# authorities in §16.8; apply_enrichment.py requires a human decision.
AGE_LABEL_CROSSWALK = {
    ("MPA", "G"): (0, "0+"),
    ("MPA", "PG-13"): (13, "12+"),
    ("BBFC", "U"): (0, "0+"),
    ("BBFC", "12A"): (12, "12+"),
    ("BBFC", "12"): (12, "12+"),
    ("ACB", "G"): (0, "0+"),
    ("ACB", "PG"): (15, "12+"),
    ("ACB", "M"): (15, "12+"),
    ("EIRIN", "G"): (0, "0+"),
    ("EIRIN", "PG12"): (12, "12+"),
    # Review-only candidates for the two additionally requested properties.
    ("FSK", "0"): (0, "0+"),
    ("FSK", "6"): (6, "6+"),
    ("FSK", "12"): (12, "12+"),
    ("FSK", "16"): (16, "16+"),
    ("FSK", "18"): (18, "18+"),
    ("JMK", "전체관람가"): (0, "0+"),
    ("JMK", "12세이상관람가"): (12, "12+"),
    ("JMK", "15세이상관람가"): (15, "12+"),
    ("JMK", "청소년관람불가"): (18, "18+"),
}
APPROVED_AGE_AUTHORITIES = {"MPA", "BBFC", "ACB", "EIRIN"}


def _normalise_age_label(value: str) -> str:
    """Normalize presentation differences, never the rating's meaning.

    Wikidata labels variously contain an authority prefix, spaced Korean
    labels, and Unicode dashes.  The lookup remains an exact crosswalk after
    this presentation cleanup; unknown labels stay unmapped for review.
    """
    value = str(value or "").strip().replace("–", "-").replace("—", "-")
    value = re.sub(
        r"^(?:MPA|BBFC|ACB|EIRIN|FSK|JMK)\s*", "", value, flags=re.IGNORECASE,
    )
    value = re.sub(r"\s*-\s*", "-", value)
    value = re.sub(r"\s+", " ", value).strip()
    if re.search(r"[가-힯]", value):
        value = value.replace(" ", "")
    return value.casefold()


_NORMALIZED_AGE_LABEL_CROSSWALK = {
    (authority, _normalise_age_label(label)): mapping
    for (authority, label), mapping in AGE_LABEL_CROSSWALK.items()
}


def qid(value: str) -> str:
    return str(value).rsplit("/", 1)[-1]


def split_values(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [part.strip() for part in str(value).split("|") if part.strip()]


def _session():
    import requests

    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/sparql-results+json"})
    return session


def run_query(query: str, *, session=None, attempts: int = 4) -> list[dict]:
    """Run a SPARQL query with bounded retries; no credentials are logged."""
    session = session or _session()
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            response = session.get(
                ENDPOINT,
                params={"query": query, "format": "json"},
                timeout=(15, 90),
            )
            if response.status_code in (429, 500, 502, 503, 504):
                last_error = RuntimeError(f"Wikidata HTTP {response.status_code}")
                time.sleep(2 * (attempt + 1))
                continue
            response.raise_for_status()
            return response.json()["results"]["bindings"]
        except Exception as exc:  # network errors are retried, then surfaced
            last_error = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"Wikidata query failed after retries: {last_error}")


def values_block(ids: Iterable[str]) -> str:
    return " ".join(f"wd:{value}" for value in sorted(set(ids)))


def discovery_query(max_items: int | None = None) -> str:
    """All media works with at least one requested exact external identifier."""
    classes = " ".join(
        f"wd:{value}" for value in (
            "Q11424", "Q24862", "Q506240", "Q202866", "Q5398426",
            "Q117467246", "Q1259759", "Q20650540", "Q63952888",
        )
    )
    limit = f" LIMIT {int(max_items)}" if max_items is not None else ""
    return f"""SELECT DISTINCT ?item WHERE {{
      VALUES ?class {{ {classes} }}
      ?item wdt:P31/wdt:P279* ?class .
      VALUES ?property {{ wdt:P345 wdt:P14449 wdt:P4086 wdt:P8729 }}
      ?item ?property ?external_id .
    }} ORDER BY ?item{limit}"""


def text_query(batch: list[str]) -> str:
    return f"""SELECT ?item ?labelEn ?labelFa ?descriptionEn ?descriptionFa WHERE {{
      VALUES ?item {{ {values_block(batch)} }}
      OPTIONAL {{ ?item rdfs:label ?labelEn . FILTER(LANG(?labelEn) = 'en') }}
      OPTIONAL {{ ?item rdfs:label ?labelFa . FILTER(LANG(?labelFa) = 'fa') }}
      OPTIONAL {{ ?item schema:description ?descriptionEn . FILTER(LANG(?descriptionEn) = 'en') }}
      OPTIONAL {{ ?item schema:description ?descriptionFa . FILTER(LANG(?descriptionFa) = 'fa') }}
    }}"""


def external_query(batch: list[str]) -> str:
    properties = " ".join(f"wdt:{prop}" for prop in EXTERNAL_PROPERTIES)
    return f"""SELECT ?item ?property ?value WHERE {{
      VALUES ?item {{ {values_block(batch)} }}
      VALUES ?property {{ {properties} }}
      ?item ?property ?value .
    }}"""


def age_query(batch: list[str]) -> str:
    properties = " ".join(f"wdt:{prop}" for prop in AGE_PROPERTIES)
    return f"""SELECT ?item ?property ?rating ?ratingLabel WHERE {{
      VALUES ?item {{ {values_block(batch)} }}
      VALUES ?property {{ {properties} }}
      ?item ?property ?rating .
      OPTIONAL {{ ?rating rdfs:label ?ratingLabel . FILTER(LANG(?ratingLabel) = 'en') }}
    }}"""


def _value(binding: Mapping, key: str) -> str:
    return str(binding.get(key, {}).get("value", ""))


def text_from_bindings(bindings: Iterable[Mapping]) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = defaultdict(dict)
    fields = {
        "labelEn": "title_en", "labelFa": "title_fa",
        "descriptionEn": "description_en", "descriptionFa": "description_fa",
    }
    for binding in bindings:
        item = qid(_value(binding, "item"))
        for source, target in fields.items():
            value = _value(binding, source).strip()
            if value and not result[item].get(target):
                result[item][target] = value
    return result


def external_from_bindings(bindings: Iterable[Mapping]) -> dict[str, dict[str, set[str]]]:
    result: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for binding in bindings:
        item = qid(_value(binding, "item"))
        prop = _value(binding, "property").rsplit("/", 1)[-1].rsplit("#", 1)[-1]
        field = EXTERNAL_PROPERTIES.get(prop)
        value = _value(binding, "value").strip()
        if field and value:
            result[item][field].add(value)
    return result


def age_records_from_bindings(bindings: Iterable[Mapping], fetched_at: str) -> dict[str, list[dict]]:
    """Convert real rating statements to reviewable, crosswalk-shaped records."""
    result: dict[str, list[dict]] = defaultdict(list)
    seen: set[tuple] = set()
    for binding in bindings:
        item = qid(_value(binding, "item"))
        prop = _value(binding, "property").rsplit("/", 1)[-1].rsplit("#", 1)[-1]
        if prop not in AGE_PROPERTIES:
            continue
        authority, region = AGE_PROPERTIES[prop]
        raw_label = _value(binding, "ratingLabel").strip() or _value(binding, "rating").strip()
        mapped = AGE_LABEL_CROSSWALK.get((authority, raw_label))
        if mapped is None:
            mapped = _NORMALIZED_AGE_LABEL_CROSSWALK.get(
                (authority, _normalise_age_label(raw_label))
            )
        numeric_age, band = mapped if mapped else (None, None)
        key = (item, prop, raw_label, numeric_age, band)
        if key in seen:
            continue
        seen.add(key)
        result[item].append({
            "authority": authority,
            "region": region,
            "source": "wikidata",
            "source_id": prop,
            "raw_label": raw_label,
            "numeric_age": numeric_age,
            "band": band,
            "is_fallback": False,
            # A fetch timestamp is provenance, not a claim that an official
            # crosswalk version was re-verified.  Missing version stays empty.
            "source_version": "",
            "fetched_at_utc": fetched_at,
            "approved_crosswalk": authority in APPROVED_AGE_AUTHORITIES and mapped is not None,
        })
    return result


def choose_age_band(records: Iterable[Mapping], origin_country: str | None = None) -> dict | None:
    """Choose through the project's existing precedence function, never by max()."""
    candidates = [dict(record) for record in records if record.get("band")]
    if not candidates:
        return None
    chosen = choose_record(candidates, origin_country)
    if chosen is None:
        return None
    chosen = dict(chosen)
    chosen["band"] = band_for_age(chosen.get("numeric_age")) or chosen.get("band")
    chosen["is_fallback"] = False
    chosen["status"] = "new" if chosen.get("approved_crosswalk") else "conflict"
    return chosen


def enrich_rows(
    rows: Iterable[Mapping],
    *,
    text: Mapping[str, Mapping[str, str]] | None = None,
    external: Mapping[str, Mapping[str, set[str]]] | None = None,
    ages: Mapping[str, list[dict]] | None = None,
    fetched_at: str | None = None,
) -> list[dict]:
    """Merge fetched values into CSV rows without dropping existing fields."""
    text = text or {}
    external = external or {}
    ages = ages or {}
    fetched_at = fetched_at or datetime.now(timezone.utc).isoformat()
    output: list[dict] = []
    for original in rows:
        row = dict(original)
        item = qid(row.get("qid", ""))
        row.update({key: value for key, value in text.get(item, {}).items() if value})
        for field in EXTERNAL_PROPERTIES.values():
            values = sorted(external.get(item, {}).get(field, set()) | set(split_values(row.get(field))))
            if values:
                row[field] = "|".join(values)
        records = ages.get(item, [])
        row["age_rating_candidates_json"] = json.dumps(records, ensure_ascii=False, sort_keys=True)
        chosen = choose_age_band(records, row.get("origin_country"))
        row["age_band_proposed"] = chosen["band"] if chosen else ""
        row["age_numeric_proposed"] = chosen.get("numeric_age") if chosen else None
        row["age_authority_proposed"] = chosen.get("authority") if chosen else ""
        row["age_region_proposed"] = chosen.get("region") if chosen else ""
        row["age_review_status"] = chosen.get("status", "unmapped") if chosen else "unmapped"
        row["source"] = "Wikidata"
        row["license"] = "CC0 structured data; review age crosswalk before canonical use"
        row["snapshot_date"] = row.get("snapshot_date") or fetched_at[:10]
        output.append(row)
    return output


def fetch_enrichment(qids: Iterable[str], *, session=None, batch_size: int = BATCH_SIZE) -> tuple[dict, dict, dict]:
    """Fetch text, exact external IDs and age statements in bounded batches."""
    ids = sorted(set(qids))
    text: dict[str, dict[str, str]] = {}
    external: dict[str, dict[str, set[str]]] = {}
    ages: dict[str, list[dict]] = {}
    fetched_at = datetime.now(timezone.utc).isoformat()
    for start in range(0, len(ids), batch_size):
        batch = ids[start : start + batch_size]
        text.update(text_from_bindings(run_query(text_query(batch), session=session)))
        external.update(external_from_bindings(run_query(external_query(batch), session=session)))
        ages.update(age_records_from_bindings(run_query(age_query(batch), session=session), fetched_at))
    return text, external, ages


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict], fieldnames: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if fieldnames is None:
        fieldnames = list(rows[0]) if rows else ["qid"]
    # Preserve the original column order and append new enrichment columns.
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=Path, default=DEFAULT_SEED)
    parser.add_argument("--out", type=Path, default=DEFAULT_SEED.with_name("catalog_enriched.csv"))
    parser.add_argument("--fetch", action="store_true", help="query Wikidata for labels/descriptions/ratings")
    parser.add_argument("--discover", action="store_true", help="discover all matching works before fetching")
    parser.add_argument("--max-items", type=int, default=None, help="explicit test cap; default is unlimited")
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    args = parser.parse_args(argv)
    if not args.seed.is_file() and not args.discover:
        parser.error(f"seed not found: {args.seed}")
    rows = read_csv(args.seed) if args.seed.is_file() else []
    if args.discover:
        bindings = run_query(discovery_query(args.max_items))
        discovered = [{"qid": qid(_value(binding, "item"))} for binding in bindings]
        by_id = {row.get("qid"): row for row in rows}
        rows = [by_id.get(row["qid"], row) for row in discovered]
    if args.fetch:
        text, external, ages = fetch_enrichment(
            [row["qid"] for row in rows], batch_size=args.batch_size
        )
    else:
        text, external, ages = {}, {}, {}
        # Reuse candidates already present in an enriched input file.
        ages = {
            row["qid"]: json.loads(row.get("age_rating_candidates_json") or "[]")
            for row in rows if row.get("age_rating_candidates_json")
        }
    enriched = enrich_rows(rows, text=text, external=external, ages=ages)
    original_fields = list(rows[0]) if rows else []
    new_fields = [field for field in enriched[0] if field not in original_fields] if enriched else []
    write_csv(args.out, enriched, original_fields + new_fields)
    print(f"wrote {len(enriched)} rows to {args.out}")
    print(f"Persian titles: {sum(bool(row.get('title_fa')) for row in enriched)}")
    print(f"Age candidates: {sum(bool(row.get('age_rating_candidates_json')) and row.get('age_rating_candidates_json') != '[]' for row in enriched)}")
    print("No canonical catalogue or ML training file was written.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
