#!/usr/bin/env python3
"""Convert MovieLens ratings into the canonical offline interaction CSV.

    python scripts/prepare_movielens.py --ratings data/raw/ml-25m/ratings.csv \
        --catalogue data/derived/catalogue.json \
        --links data/raw/ml-25m/links.csv \
        --out data/raw/interactions.csv

The source rating remains a 0.5–5.0 MovieLens value.  The model weight is
derived by first applying ``(r - 0.5) * 10 / 4.5`` and then the project's
linear 0–10 rating map (§16.7/§16.12).  In particular, this is *not* a ±1
classification: for example, 5 stars has weight 1, while 4 stars has weight
5/9.  Converted values strictly between 4 and 6 are neutral and are omitted
from the training view.

MovieLens ids are training-only, namespaced user keys (``ml25m:u<id>`` by
default).  A reviewed catalogue crosswalk is mandatory: raw MovieLens movie
ids and unreviewed aliases are never silently used as project title ids.  No
account data is copied, and a served user is never matched to one of these
dataset users.

By default every mapped, non-neutral source row is retained, including
repeated user/item rows; :func:`apps.api.ml.split.three_way_split` performs the
approved signed, clipped per-pair collapse later.  The optional per-user caps
exist only for explicit legacy diagnostics and default to unlimited (0).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from apps.api.ml.graph_data import interaction_weight  # noqa: E402


#: C-153: 0.5–5.0 stars -> 0–10, preserving the source scale's endpoints.
POSITIVE_AT = 6.0
NEGATIVE_AT = 4.0
DEFAULT_USER_PREFIX = "ml25m:u"
OUTPUT_FIELDS = [
    "user_key", "title_id", "source", "event_type", "value", "weight", "ts_utc",
    # Compatibility aliases for older offline callers.  They contain the same
    # values as the canonical columns above, not a second data representation.
    "user_id", "rating",
]


def movie_lens_to_ten(stars: float) -> float:
    """Convert a MovieLens rating without writing back to the source row."""
    try:
        value = float(stars)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid MovieLens rating: {stars!r}") from exc
    if not math.isfinite(value) or not 0.5 <= value <= 5.0:
        raise ValueError(f"MovieLens rating must be between 0.5 and 5: {stars!r}")
    return (value - 0.5) * 10.0 / 4.5


def project_weight(stars: float) -> float | None:
    """Return the linear signed model weight, or ``None`` for neutral ratings.

    The thresholds are applied *after* C-153 rescaling.  Values in the open
    neutral band (4, 6), including the exact converted 5, have no training
    preference and are therefore returned as ``None``.
    """
    scaled = movie_lens_to_ten(stars)
    if NEGATIVE_AT < scaled < POSITIVE_AT:
        return None
    weight = interaction_weight(rating=scaled)
    return None if weight == 0 else weight


def _alias_source_id(alias: Any) -> tuple[str | None, str | None]:
    """Return ``(source, source_id)`` for supported alias representations."""
    if isinstance(alias, dict):
        source = alias.get("source", alias.get("type"))
        source_id = alias.get("source_id", alias.get("id", alias.get("key")))
        if source is None and isinstance(source_id, str) and ":" in source_id:
            source, source_id = source_id.split(":", 1)
        return (
            str(source).strip().lower() if source not in (None, "") else None,
            str(source_id).strip() if source_id not in (None, "") else None,
        )
    if isinstance(alias, str) and ":" in alias:
        source, source_id = alias.split(":", 1)
        return source.strip().lower(), source_id.strip()
    return None, None


def movielens_ids(record: dict) -> set[str]:
    """All MovieLens identifiers carried by a record, for audit only.

    This includes raw plural values and unverified aliases.  Training uses
    :func:`reviewed_movielens_ids` instead.  IMDb and TMDb identifiers are
    deliberately not fallback join keys.
    """
    values: set[str] = set()

    def add(value: Any) -> None:
        if value not in (None, ""):
            text = str(value).strip()
            if text:
                values.add(text)

    add(record.get("movielens_id"))
    plural = record.get("movielens_ids")
    if isinstance(plural, (list, tuple, set)):
        for value in plural:
            add(value)
    else:
        add(plural)

    aliases = record.get("aliases") or []
    if isinstance(aliases, dict):
        aliases = [aliases]
    for alias in aliases:
        source, source_id = _alias_source_id(alias)
        if source in {"movielens", "ml25m"}:
            add(source_id)

    # Some catalogue exports use an external_ids mapping instead of aliases.
    external = record.get("external_ids") or {}
    if isinstance(external, dict):
        for key in ("movielens", "movielens_id", "ml25m"):
            value = external.get(key)
            if isinstance(value, (list, tuple, set)):
                for item in value:
                    add(item)
            else:
                add(value)
    return values


def _reviewed_alias(alias: Any) -> bool:
    """Whether an alias carries an auditable reviewer decision."""
    if not isinstance(alias, dict):
        return False
    if str(alias.get("match_method") or "").strip().lower() != "reviewed":
        return False
    return bool(
        str(alias.get("reviewed_by") or "").strip()
        and str(alias.get("reviewed_at") or "").strip()
    )


def reviewed_movielens_ids(record: dict) -> set[str]:
    """Return only MovieLens IDs allowed to enter a training crosswalk.

    ``movielens_id`` is the importer's curated singular field (the legacy
    hand-authored catalogue representation).  Raw ``movielens_ids`` values and
    ``exact_id`` aliases are deliberately not sufficient: they need an
    explicit ``reviewed`` alias with reviewer and review timestamp.  This keeps
    provenance separate from syntactic ID equality.
    """
    values: set[str] = set()

    def add(value: Any) -> None:
        if value not in (None, ""):
            text = str(value).strip()
            if text:
                values.add(text)

    add(record.get("movielens_id"))
    aliases = record.get("aliases") or []
    if isinstance(aliases, dict):
        aliases = [aliases]
    for alias in aliases:
        source, source_id = _alias_source_id(alias)
        if source in {"movielens", "ml25m"} and _reviewed_alias(alias):
            add(source_id)
    return values


def timestamp_utc(value: Any) -> str:
    """Convert MovieLens Unix seconds to the evaluation CSV's UTC format."""
    try:
        seconds = float(value)
        if not math.isfinite(seconds):
            return ""
        parsed = datetime.fromtimestamp(seconds, tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return ""
    return parsed.isoformat().replace("+00:00", "Z")


def _catalogue_records(catalogue_path: Path) -> list[dict]:
    payload = json.loads(catalogue_path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        payload = payload.get("catalogue", payload.get("titles", payload.get("items")))
    if not isinstance(payload, list):
        raise ValueError("catalogue JSON must be an array or contain catalogue/titles")
    records = []
    for record in payload:
        if not isinstance(record, dict) or record.get("id") in (None, ""):
            raise ValueError("every catalogue record needs a non-empty id")
        records.append(record)
    return records


def _direct_crosswalk(records: Iterable[dict]) -> tuple[dict[str, str], int]:
    """Build an unambiguous direct-alias crosswalk, failing closed on conflicts."""
    direct: dict[str, set[str]] = defaultdict(set)
    for record in records:
        title_id = str(record["id"])
        for source_id in reviewed_movielens_ids(record):
            direct[source_id].add(title_id)
    crosswalk: dict[str, str] = {}
    conflicts = 0
    for source_id, candidates in direct.items():
        if len(candidates) == 1:
            crosswalk[source_id] = next(iter(candidates))
        else:
            # Keep an explicit empty marker so callers can distinguish an
            # ambiguous alias from an alias absent from the catalogue.
            crosswalk[source_id] = ""
            conflicts += 1
    return crosswalk, conflicts


def build_crosswalk(catalogue_path: Path, links_path: Path) -> tuple[dict[str, str], int]:
    """Join only exact MovieLens IDs; IMDb/TMDB are never training join keys."""
    records = _catalogue_records(catalogue_path)
    direct: dict[str, set[str]] = defaultdict(set)
    for record in records:
        title_id = str(record["id"])
        for source_id in reviewed_movielens_ids(record):
            direct[source_id].add(title_id)

    crosswalk: dict[str, str] = {}
    conflicts = 0
    with links_path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if "movieId" not in (reader.fieldnames or []):
            raise ValueError("links.csv must contain movieId")
        for row in reader:
            movie_id = (row.get("movieId") or "").strip()
            if not movie_id:
                continue
            candidates = set(direct.get(movie_id, set()))
            if len(candidates) == 1:
                crosswalk[movie_id] = next(iter(candidates))
            elif candidates:
                conflicts += 1
    return crosswalk, conflicts


def _evenly_spaced(values: list[dict], cap: int) -> list[dict]:
    """Select at most ``cap`` rows without privileging source order/ids."""
    if cap <= 0 or len(values) <= cap:
        return values
    # Include both endpoints and use integer positions for determinism.
    positions = sorted({round(index * (len(values) - 1) / (cap - 1)) for index in range(cap)}) if cap > 1 else [0]
    return [values[position] for position in positions]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ratings", type=Path, required=True,
                        help="MovieLens ratings.csv (userId,movieId,rating,timestamp)")
    parser.add_argument("--out", type=Path,
                        default=Path("data/raw/interactions.csv"))
    parser.add_argument("--catalogue", type=Path, default=None,
                        help="catalogue.json containing exact verified MovieLens aliases")
    parser.add_argument("--links", type=Path, default=None,
                        help="MovieLens links.csv used with --catalogue to build a safe crosswalk")
    parser.add_argument("--positive-per-user", type=int, default=0,
                        help="optional diagnostic cap; 0 (default) keeps every positive row")
    parser.add_argument("--negative-per-user", type=int, default=0,
                        help="optional diagnostic cap; 0 (default) keeps every negative row")
    parser.add_argument("--user-prefix", default=DEFAULT_USER_PREFIX,
                        help="dataset user-key prefix (default: ml25m:u)")
    args = parser.parse_args(argv)

    if not args.ratings.is_file():
        print(f"ratings not found: {args.ratings}", file=sys.stderr)
        return 1
    if args.catalogue is None:
        print("--catalogue is required: MovieLens ratings need a verified movielens alias", file=sys.stderr)
        return 1
    if not args.catalogue.is_file():
        print(f"catalogue not found: {args.catalogue}", file=sys.stderr)
        return 1
    if args.positive_per_user < 0 or args.negative_per_user < 0:
        print("per-user caps must be non-negative", file=sys.stderr)
        return 1
    if not args.user_prefix:
        print("--user-prefix must not be empty", file=sys.stderr)
        return 1

    try:
        records = _catalogue_records(args.catalogue)
        if args.links is not None:
            if not args.links.is_file():
                print(f"MovieLens links file not found: {args.links}", file=sys.stderr)
                return 1
            crosswalk, conflicts = build_crosswalk(args.catalogue, args.links)
        else:
            crosswalk, conflicts = _direct_crosswalk(records)
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"could not build MovieLens crosswalk: {exc}", file=sys.stderr)
        return 1
    if not any(crosswalk.values()):
        print(
            "no catalogue titles matched MovieLens IDs by a reviewed, exact, "
            "unambiguous alias; refresh the verified catalogue crosswalk before training",
            file=sys.stderr,
        )
        return 1

    # Keep source rows until the common splitter performs the approved collapse.
    # Each entry is (user_key, title_id, raw_stars, weight, timestamp, source_index).
    converted: list[tuple[str, str, float, float, str, int]] = []
    skipped_neutral = 0
    skipped_unmapped = 0
    skipped_invalid = 0
    with args.ratings.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = {"userId", "movieId", "rating"} - set(reader.fieldnames or [])
        if missing:
            print(f"{args.ratings} is missing columns: {sorted(missing)}", file=sys.stderr)
            return 1
        for line, row in enumerate(reader, start=2):
            try:
                stars = float(row["rating"])
                weight = project_weight(stars)
            except (TypeError, ValueError) as exc:
                skipped_invalid += 1
                print(f"{args.ratings}:{line}: {exc}", file=sys.stderr)
                continue
            if weight is None:
                skipped_neutral += 1
                continue
            title_id = crosswalk.get(str(row["movieId"]).strip())
            if not title_id:
                skipped_unmapped += 1
                continue
            source_user = (row.get("userId") or "").strip()
            if not source_user:
                skipped_invalid += 1
                print(f"{args.ratings}:{line}: empty userId", file=sys.stderr)
                continue
            user_id = f"{args.user_prefix}{source_user}"
            converted.append((
                user_id, title_id, stars, weight, timestamp_utc(row.get("timestamp")), line,
            ))

    if not converted:
        print("no usable interactions produced", file=sys.stderr)
        return 1

    # Optional caps are explicitly diagnostic; the normal path never subsamples.
    if args.positive_per_user or args.negative_per_user:
        grouped: dict[tuple[str, bool], list[tuple]] = defaultdict(list)
        for row in converted:
            grouped[(row[0], row[3] > 0)].append(row)
        converted = []
        for (user_id, positive), rows in sorted(grouped.items()):
            cap = args.positive_per_user if positive else args.negative_per_user
            converted.extend(_evenly_spaced(rows, cap))

    converted.sort(key=lambda row: (row[0], row[1], row[4], row[5]))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS)
        writer.writeheader()
        for user_id, title_id, stars, weight, ts_utc, _line in converted:
            raw = format(stars, ".17g")
            writer.writerow({
                "user_key": user_id,
                "user_id": user_id,
                "title_id": title_id,
                "source": "movielens",
                "event_type": "",
                "value": raw,
                "rating": raw,
                "weight": format(weight, ".17g"),
                "ts_utc": ts_utc,
            })

    per_user = Counter(row[0] for row in converted)
    print(f"wrote {args.out}")
    print(f"  rows:            {len(converted)}")
    print(f"  users:           {len(per_user)}")
    print(f"  positives:       {sum(1 for row in converted if row[3] > 0)}")
    print(f"  negatives:       {sum(1 for row in converted if row[3] < 0)}")
    print(f"  neutral (dropped): {skipped_neutral}")
    print(f"  invalid (skipped): {skipped_invalid}")
    print(f"  mapped MovieLens titles: {sum(bool(value) for value in crosswalk.values())}")
    print(f"  unmapped interactions:  {skipped_unmapped}")
    if conflicts:
        print(f"  ambiguous/conflicting links skipped: {conflicts}")
    if args.positive_per_user or args.negative_per_user:
        print("  diagnostic caps applied; regenerate without caps for the full training view")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
