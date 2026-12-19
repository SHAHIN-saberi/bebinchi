#!/usr/bin/env python3
"""Create a review-only metadata enrichment CSV (§16.16/C-491).

    python scripts/enrich_metadata.py --dry-run \
        --catalogue data/derived/catalogue.json \
        --enrichment datasets/raw/wikidata/catalog_enriched.csv

This command never writes the canonical catalogue.  Every suggestion carries
source, match evidence, licence and a blank review decision.  Exact IDs are
high-confidence suggestions, not automatic writes; title/year matches are low
confidence; conflicting values remain conflicts.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

REVIEW_FIELDS = [
    "title_id", "field", "current_value", "proposed_value", "source",
    "source_id", "source_version_or_fetched_at", "match_method",
    "match_evidence", "confidence", "license_note", "status", "decision",
    "reviewed_by", "reviewed_at",
]
ALLOWED_FIELDS = {
    "title_fa", "synopsis_fa", "synopsis_en", "movielens_id", "imdb_id",
    "myanimelist_id", "anilist_id", "tvmaze_id", "age_band", "age_numeric",
    "age_is_fallback", "age_authority", "age_region",
}
SOURCE_LICENSES = {
    "wikidata": "Wikidata CC0 structured data; verify before canonical use",
    "tvmaze": "TVmaze CC BY-SA; exact match and human review required",
    "movielens": "local MovieLens data; exact MovieLens alias only",
    "anime": "local Anime data; exact anime alias only",
}


@contextmanager
def import_lock(path: Path):
    """Hold the same advisory lock an importer can use, without deleting it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as handle:
        try:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (ImportError, OSError) as exc:
            raise RuntimeError(f"cannot acquire import lock: {path}") from exc
        try:
            yield
        finally:
            try:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except ImportError:
                pass


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _aliases(record: dict) -> list[dict]:
    result = list(record.get("aliases") or [])
    for source, field in (("movielens", "movielens_id"), ("imdb", "imdb_id"),
                          ("myanimelist", "myanimelist_id"), ("anilist", "anilist_id"),
                          ("tvmaze", "tvmaze_id")):
        if record.get(field):
            result.append({"source": source, "source_id": str(record[field])})
        plural = record.get(f"{source}_ids")
        if isinstance(plural, (list, tuple, set)):
            result.extend(
                {"source": source, "source_id": str(value)}
                for value in plural if value not in (None, "")
            )
        elif plural not in (None, ""):
            result.append({"source": source, "source_id": str(plural)})
    return result


def _enrichment_for(record: dict, rows: list[dict]) -> dict | None:
    qids = {str(record.get("source_id") or "")}
    qids.update(
        str(alias.get("source_id"))
        for alias in record.get("aliases") or []
        if alias.get("source") == "wikidata" and alias.get("source_id")
    )
    qids.discard("")
    for row in rows:
        if str(row.get("qid") or "") in qids:
            return row
    return None


def _row(record: dict, field: str, proposed, source: str, source_id: str,
         version: str, method: str, evidence: str, confidence: str,
         status: str = "new") -> dict:
    current = record.get(field)
    alias_fields = {
        "movielens_id", "imdb_id", "myanimelist_id", "anilist_id", "tvmaze_id"
    }
    if field in alias_fields:
        current = "|".join(sorted(_alias_values(record, source)))
    elif field.endswith("_id"):
        current = _aliases(record)
    return {
        "title_id": str(record["id"]),
        "field": field,
        "current_value": _text(current),
        "proposed_value": _text(proposed),
        "source": source,
        "source_id": source_id,
        "source_version_or_fetched_at": version or "",
        "match_method": method,
        "match_evidence": evidence,
        "confidence": confidence,
        "license_note": SOURCE_LICENSES.get(source, "review source and licence"),
        "status": status,
        "decision": "",
        "reviewed_by": "",
        "reviewed_at": "",
    }


def _alias_values(record: dict, source: str) -> set[str]:
    return {
        str(alias.get("source_id"))
        for alias in _aliases(record)
        if alias.get("source") == source and alias.get("source_id") is not None
    }


def propose_changes(catalogue: list[dict], enrichment_rows: list[dict]) -> list[dict]:
    """Build deterministic proposals; no canonical object is mutated."""
    proposals: list[dict] = []
    for record in catalogue:
        enriched = _enrichment_for(record, enrichment_rows)
        if enriched is None:
            continue
        version = enriched.get("snapshot_date") or enriched.get("fetched_at_utc") or ""
        qid_value = str(enriched.get("qid") or record.get("source_id") or "")
        for field, source_field in (("title_fa", "title_fa"), ("synopsis_fa", "description_fa"),
                                    ("synopsis_en", "description_en")):
            proposed = (enriched.get(source_field) or "").strip()
            if not proposed:
                continue
            current = record.get(field)
            status = "duplicate" if current == proposed else "new"
            proposals.append(_row(
                record, field, proposed, "wikidata", qid_value, version,
                "wikidata_label", f"exact QID {qid_value}; language-tagged {source_field}",
                "low", status,
            ))

        for source, field, seed_field in (
            ("movielens", "movielens_id", "movielens_ids"),
            ("imdb", "imdb_id", "imdb_ids"),
            ("myanimelist", "myanimelist_id", "myanimelist_ids"),
            ("anilist", "anilist_id", "anilist_ids"),
        ):
            values = sorted({value for value in (enriched.get(seed_field) or "").split("|") if value})
            existing = _alias_values(record, source)
            for value in values:
                status = "duplicate" if value in existing else "new"
                proposals.append(_row(
                    record, field, value, "wikidata", value, version,
                    "exact_id", f"Wikidata exact external identifier; existing aliases={sorted(existing)}",
                    "high", status,
                ))

        raw_age_candidates = (enriched.get("age_rating_candidates_json") or "").strip()
        if raw_age_candidates and raw_age_candidates != "[]":
            try:
                candidates = json.loads(enriched["age_rating_candidates_json"])
            except (TypeError, ValueError):
                candidates = []
            chosen_band = enriched.get("age_band_proposed") or ""
            chosen_authority = enriched.get("age_authority_proposed") or ""
            chosen_region = enriched.get("age_region_proposed") or ""
            chosen = next((
                item for item in candidates
                if item.get("band") == chosen_band
                and (not chosen_authority or item.get("authority") == chosen_authority)
                and (not chosen_region or item.get("region") == chosen_region)
            ), None)
            if chosen is None and not chosen_authority:
                # Backward compatibility with early review CSVs that stored
                # only the proposed band.
                chosen = next(
                    (item for item in candidates if item.get("band") == chosen_band), None
                )
            if chosen is not None:
                status = "conflict" if chosen.get("status") == "conflict" else "new"
                for field, key in (("age_band", "band"), ("age_numeric", "numeric_age"),
                                   ("age_is_fallback", "is_fallback"),
                                   ("age_authority", "authority"), ("age_region", "region")):
                    proposed = chosen.get(key)
                    if proposed is None and field == "age_numeric":
                        continue
                    current = record.get(field)
                    if field == "age_is_fallback":
                        current = bool(current)
                    if current == proposed or (field == "age_band" and current == proposed):
                        row_status = "duplicate"
                    else:
                        row_status = status
                    proposals.append(_row(
                        record, field, proposed, "wikidata", chosen.get("source_id") or qid_value,
                        chosen.get("fetched_at_utc") or version, "age_crosswalk",
                        f"choose_record candidate {chosen.get('authority')}/{chosen.get('raw_label')}; "
                        f"approved_crosswalk={chosen.get('approved_crosswalk')}",
                        "medium" if chosen.get("approved_crosswalk") else "low", row_status,
                    ))
            else:
                # An unmapped rating is visible in review, never silently 12+.
                proposals.append(_row(
                    record, "age_band", "", "wikidata", qid_value, version,
                    "age_crosswalk", "no approved numeric crosswalk candidate; fallback remains internal",
                    "low", "conflict",
                ))

    # If two sources propose different values for one field, mark every such
    # row conflict.  A human must resolve the evidence before acceptance.
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for proposal in proposals:
        grouped[(proposal["title_id"], proposal["field"])].append(proposal)
    for group in grouped.values():
        values = {row["proposed_value"] for row in group if row["proposed_value"]}
        if len(values) > 1:
            for row in group:
                row["status"] = "conflict"
    return sorted(proposals, key=lambda row: (row["title_id"], row["field"], row["source_id"], row["proposed_value"]))


def tvmaze_exact_candidates(title: str, year: int | None, *, session=None) -> list[dict]:
    """Optional TVmaze search restricted to exact title and premiere year."""
    if not title.strip():
        return []
    if session is None:
        import requests
        session = requests.Session()
    response = session.get("https://api.tvmaze.com/search/shows", params={"q": title}, timeout=30)
    response.raise_for_status()
    result = []
    for item in response.json():
        show = item.get("show") or {}
        if (show.get("name") or "").strip().casefold() != title.strip().casefold():
            continue
        premiered = show.get("premiered") or ""
        if year is not None and not premiered.startswith(str(year)):
            continue
        result.append({"tvmaze_id": str(show.get("id")), "title": show.get("name"), "year": year})
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--catalogue", type=Path, required=True)
    parser.add_argument("--enrichment", type=Path, required=True)
    parser.add_argument("--review-dir", type=Path, default=ROOT / "data/review")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--lock", type=Path, default=ROOT / "data/.import.lock")
    parser.add_argument("--dry-run", action="store_true", required=True)
    parser.add_argument("--tvmaze", action="store_true", help="also propose exact title+year TVmaze matches")
    args = parser.parse_args(argv)
    if not args.catalogue.is_file() or not args.enrichment.is_file():
        parser.error("catalogue and enrichment input files must exist")
    catalogue = read_json(args.catalogue)
    if not isinstance(catalogue, list):
        parser.error("catalogue must be a JSON array")
    enrichment_rows = read_csv(args.enrichment)
    output = args.out or args.review_dir / f"enrichment_{datetime.now(timezone.utc).date().isoformat()}.csv"
    try:
        with import_lock(args.lock):
            proposals = propose_changes(catalogue, enrichment_rows)
            if args.tvmaze:
                # TVmaze is opt-in and exact-only.  It is deliberately not a
                # fuzzy title search or a source of training interactions.
                for record in catalogue:
                    title = record.get("title_en") or record.get("title_original") or ""
                    for candidate in tvmaze_exact_candidates(title, record.get("release_year")):
                        proposals.append(_row(
                            record, "tvmaze_id", candidate["tvmaze_id"], "tvmaze",
                            candidate["tvmaze_id"], datetime.now(timezone.utc).isoformat(),
                            "exact_title_year", f"exact title and year: {title} {record.get('release_year')}",
                            "low", "new",
                        ))
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=REVIEW_FIELDS)
                writer.writeheader()
                writer.writerows(proposals)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    counts = Counter(row["field"] for row in proposals)
    print(f"wrote {len(proposals)} review rows to {output}")
    print("coverage by field: " + ", ".join(f"{key}={value}" for key, value in sorted(counts.items())))
    if not os.environ.get("BBCHI_OMDB_API_KEY"):
        print("OMDb skipped: BBCHI_OMDB_API_KEY is empty")
    print("canonical catalogue unchanged; human decisions are required")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
