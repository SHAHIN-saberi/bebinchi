#!/usr/bin/env python3
"""Apply only human-accepted rows from an enrichment review file.

    python scripts/apply_enrichment.py --catalogue data/derived/catalogue.json \
        --review data/review/enrichment_2026-12-18.csv --reviewed-by reviewer

The input catalogue is updated atomically after each title's accepted changes
have been validated as a group.  Reject/defer/blank decisions and conflicts do
not change data.  The command writes an audit CSV; it does not contact Neo4j,
and a subsequent catalogue load is a separate explicit operation.
"""

from __future__ import annotations

import argparse
import copy
import csv
import json
import os
import sys
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SCALAR_FIELDS = {
    "title_fa", "synopsis_fa", "synopsis_en", "age_band", "age_numeric",
    "age_is_fallback", "age_authority", "age_region",
}
ALIAS_FIELDS = {
    "movielens_id": "movielens",
    "imdb_id": "imdb",
    "myanimelist_id": "myanimelist",
    "anilist_id": "anilist",
    "tvmaze_id": "tvmaze",
}
AUDIT_FIELDS = [
    "title_id", "field", "decision", "applied", "reason", "reviewed_by",
    "reviewed_at",
]


def read_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes"}


def _alias(record: dict, source: str, source_id: str) -> bool:
    return any(
        alias.get("source") == source and str(alias.get("source_id")) == source_id
        for alias in record.get("aliases") or []
    )


def _alias_values(record: dict, source: str) -> set[str]:
    values = {
        str(alias.get("source_id"))
        for alias in record.get("aliases") or []
        if alias.get("source") == source and alias.get("source_id") is not None
    }
    scalar = record.get(f"{source}_id")
    if scalar not in (None, ""):
        values.add(str(scalar))
    plural = record.get(f"{source}_ids")
    if isinstance(plural, (list, tuple, set)):
        values.update(str(value) for value in plural if value not in (None, ""))
    elif plural not in (None, ""):
        values.add(str(plural))
    return values


def _add_alias(record: dict, source: str, source_id: str, row: dict) -> None:
    aliases = record.setdefault("aliases", [])
    if not _alias(record, source, source_id):
        aliases.append({
            "source": source,
            "source_id": source_id,
            "match_method": "reviewed",
            "reviewed_by": row.get("reviewed_by") or "",
            "reviewed_at": row.get("reviewed_at") or "",
        })
    plural_field = f"{source}_ids"
    if plural_field in record:
        plural = record[plural_field]
        if not isinstance(plural, list):
            plural = [plural] if plural not in (None, "") else []
            record[plural_field] = plural
        if source_id not in {str(value) for value in plural}:
            plural.append(source_id)
    record[f"{source}_id"] = source_id


def _convert(field: str, value: str):
    if field == "age_numeric":
        return int(value) if value not in (None, "") else None
    if field == "age_is_fallback":
        return _bool(value)
    return value if value != "" else None


def apply_review(
    catalogue: list[dict],
    rows: list[dict],
    *,
    reviewed_by: str | None = None,
    reviewed_at: str | None = None,
    allow_stale: bool = False,
) -> tuple[list[dict], list[dict]]:
    """Return `(updated_catalogue, audit_rows)` without mutating the input.

    All accepted rows for one title are applied to a deep copy as one unit.  A
    stale current-value check or an invalid row rejects that title's transaction.
    Duplicate rows are audited as duplicates, never counted as new changes.
    """
    by_title: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_title[str(row.get("title_id") or "")].append(dict(row))
    updated = copy.deepcopy(catalogue)
    positions = {str(record["id"]): index for index, record in enumerate(updated)}
    audit: list[dict] = []

    for title_id, title_rows in sorted(by_title.items()):
        accepted = [row for row in title_rows if (row.get("decision") or "").strip().lower() == "accept"]
        if not accepted:
            for row in title_rows:
                audit.append({
                    "title_id": title_id, "field": row.get("field", ""),
                    "decision": row.get("decision", ""), "applied": "false",
                    "reason": "not_accepted", "reviewed_by": row.get("reviewed_by", ""),
                    "reviewed_at": row.get("reviewed_at", ""),
                })
            continue
        if title_id not in positions:
            for row in accepted:
                audit.append({**row, "applied": "false", "reason": "unknown_title"})
            continue
        reviewer = reviewed_by or ""
        timestamp = reviewed_at or ""
        # CLI values fill missing review metadata, but never replace an
        # explicitly recorded reviewer with a different identity.
        for row in accepted:
            row["reviewed_by"] = row.get("reviewed_by") or reviewer
            row["reviewed_at"] = row.get("reviewed_at") or timestamp
        if any(not row["reviewed_by"] or not row["reviewed_at"] for row in accepted):
            for row in accepted:
                audit.append({**row, "applied": "false", "reason": "review_metadata_required"})
            continue

        record = updated[positions[title_id]]
        transaction = copy.deepcopy(record)
        errors: list[str] = []
        skipped_reasons: dict[int, str] = {}

        # Two accepted rows for one field are not an implicit last-write-wins.
        proposed_by_field: dict[str, set[str]] = defaultdict(set)
        for row in accepted:
            field = row.get("field") or ""
            status = (row.get("status") or "").strip().lower()
            if status not in {"duplicate", "conflict"} and field:
                proposed_by_field[field].add(row.get("proposed_value") or "")
        for field, values in proposed_by_field.items():
            if len(values) > 1:
                errors.append(f"{field}:multiple_accepted_values")

        for row in accepted:
            field = row.get("field") or ""
            status = (row.get("status") or "").strip().lower()
            if status == "duplicate":
                skipped_reasons[id(row)] = "already_duplicate"
                continue
            if status == "conflict":
                errors.append(f"{field}:status_conflict")
                continue
            if field not in SCALAR_FIELDS and field not in ALIAS_FIELDS:
                errors.append(f"{field}:unsupported_field")
                continue
            proposed = row.get("proposed_value") or ""
            if field in ALIAS_FIELDS and not proposed:
                errors.append(f"{field}:empty_alias")
                continue
            if field.startswith("age_") and not allow_stale:
                from apps.api.catalog.taxonomy.age import AGE_REVIEW_DATE

                version = (row.get("source_version_or_fetched_at") or "")[:10]
                if not version or version < AGE_REVIEW_DATE:
                    errors.append(f"{field}:stale_or_unversioned_age_source")
            if field in SCALAR_FIELDS:
                current = record.get(field)
                expected = row.get("current_value") or ""
                if field == "age_is_fallback":
                    current_text = "true" if _bool(current) else "false"
                else:
                    current_text = "" if current is None else str(current)
                # The review is a versioned optimistic-concurrency token.  A
                # blank token is valid only while the canonical value is blank.
                if current_text != expected:
                    errors.append(f"{field}:stale_review")
                try:
                    transaction[field] = _convert(field, proposed)
                except (TypeError, ValueError):
                    errors.append(f"{field}:invalid_value")
            else:
                source = ALIAS_FIELDS[field]
                existing = _alias_values(transaction, source)
                if proposed in existing:
                    skipped_reasons[id(row)] = "already_duplicate"
                    continue
                if existing:
                    # Do not silently choose between two IDs from one source.
                    errors.append(f"{field}:alias_conflict")
                    continue
                expected_ids = {
                    value.strip() for value in (row.get("current_value") or "").split("|")
                    if value.strip()
                }
                if expected_ids != existing:
                    errors.append(f"{field}:stale_review")
                    continue
                _add_alias(transaction, source, proposed, row)
        if errors:
            for row in accepted:
                audit.append({**row, "applied": "false", "reason": ";".join(errors)})
            continue
        updated[positions[title_id]] = transaction
        for row in accepted:
            reason = skipped_reasons.get(id(row))
            audit.append({
                **row, "applied": "false" if reason else "true",
                "reason": reason or "accepted",
            })
    return updated, audit


def write_json_atomic(path: Path, payload: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--catalogue", type=Path, required=True)
    parser.add_argument("--review", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None, help="default: update --catalogue atomically")
    parser.add_argument("--audit", type=Path, default=None)
    parser.add_argument("--lock", type=Path, default=ROOT / "data/.import.lock",
                        help="same advisory lock used by the catalogue importer")
    parser.add_argument("--reviewed-by", default="")
    parser.add_argument("--reviewed-at", default="")
    parser.add_argument("--allow-stale", action="store_true",
                        help="explicitly accept an older/unversioned age crosswalk after review")
    args = parser.parse_args(argv)
    if not args.catalogue.is_file() or not args.review.is_file():
        parser.error("catalogue and review files must exist")
    if not args.reviewed_at:
        args.reviewed_at = datetime.now(timezone.utc).isoformat()
    # Applying a reviewed file is a write operation too: it must not race an
    # importer holding the canonical catalogue lock.
    from scripts.enrich_metadata import import_lock

    try:
        with import_lock(args.lock):
            catalogue = json.loads(args.catalogue.read_text(encoding="utf-8"))
            if not isinstance(catalogue, list):
                parser.error("catalogue must be a JSON array")
            rows = read_csv(args.review)
            updated, audit = apply_review(
                catalogue, rows, reviewed_by=args.reviewed_by, reviewed_at=args.reviewed_at,
                allow_stale=args.allow_stale,
            )
            output = args.out or args.catalogue
            write_json_atomic(output, updated)
            audit_path = args.audit or args.review.with_name(args.review.stem + ".applied.csv")
            audit_path.parent.mkdir(parents=True, exist_ok=True)
            with audit_path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=AUDIT_FIELDS, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(audit)
    except (OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    applied = sum(row["applied"] == "true" for row in audit)
    print(f"applied {applied} accepted field changes; wrote {output}")
    print(f"audit: {audit_path}")
    print("Neo4j was not changed; run scripts/load_catalogue.py explicitly if required.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
