#!/usr/bin/env python3
"""Convert MovieLens 25M ratings into the trainer's interaction CSV.

    python scripts/prepare_movielens.py --ratings data/raw/ml-25m/ratings.csv \
        --out data/raw/interactions.csv

The mapping is the approved one (§16.7/§16.12): first convert the 0.5–5.0
MovieLens scale with ``(r - 0.5) * 10 / 4.5`` (0–10), then apply the approved
thresholds: converted value **6 or more** is positive (`1.0`), **4 or less**
is negative (`-1.0`), and values between them are neutral and dropped.

MovieLens ids are used as training-only user keys — the file carries no
account data, and no served user is ever matched to one (see
`scripts/train_stage1.py`). The movie id is NOT a project title id; a
`--catalogue` is required and supplies the exact MovieLens crosswalk; without
it the command fails closed rather than silently mis-joining raw movie IDs.
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

#: C-153: 0.5–5.0 stars -> 0–10, preserving the source scale's endpoints.
POSITIVE_AT = 6.0
NEGATIVE_AT = 4.0


def movie_lens_to_ten(stars: float) -> float:
    """Convert a MovieLens rating without writing back to the source row."""
    return (stars - 0.5) * 10.0 / 4.5


def project_weight(stars: float) -> float | None:
    scaled = movie_lens_to_ten(stars)
    if scaled >= POSITIVE_AT:
        return 1.0
    if scaled <= NEGATIVE_AT:
        return -1.0
    return None                      # converted 4 < value < 6 is neutral


def movielens_ids(record: dict) -> set[str]:
    """All exact MovieLens identifiers carried by a catalogue record."""
    values: set[str] = set()
    scalar = record.get("movielens_id")
    if scalar not in (None, ""):
        values.add(str(scalar))
    plural = record.get("movielens_ids")
    if isinstance(plural, (list, tuple, set)):
        values.update(str(value) for value in plural if value not in (None, ""))
    elif plural not in (None, ""):
        values.add(str(plural))
    values.update(
        str(alias.get("source_id"))
        for alias in record.get("aliases") or []
        if alias.get("source") == "movielens" and alias.get("source_id") is not None
    )
    return values


def timestamp_utc(value) -> str:
    """Convert MovieLens Unix seconds to the evaluation CSV's UTC format."""
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return ""
    try:
        parsed = datetime.fromtimestamp(seconds, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return ""
    return parsed.isoformat().replace("+00:00", "Z")


def build_crosswalk(catalogue_path: Path, links_path: Path) -> tuple[dict[str, str], int]:
    """Join only exact MovieLens IDs; IMDb/TMDB are never training join keys."""
    import json

    catalogue = json.loads(catalogue_path.read_text(encoding="utf-8"))
    direct: dict[str, set[str]] = {}
    for record in catalogue:
        title_id = str(record["id"])
        for source_id in movielens_ids(record):
            direct.setdefault(source_id, set()).add(title_id)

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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ratings", type=Path, required=True,
                        help="MovieLens ratings.csv (userId,movieId,rating,timestamp)")
    parser.add_argument("--out", type=Path,
                        default=Path("data/raw/interactions.csv"))
    parser.add_argument("--catalogue", type=Path, default=None,
                        help="catalogue.json containing exact external IDs")
    parser.add_argument("--links", type=Path, default=None,
                        help="MovieLens links.csv used with --catalogue to build a safe crosswalk")
    parser.add_argument("--positive-per-user", type=int, default=20,
                        help="cap positive rows per user to limit MovieLens dominance")
    parser.add_argument("--negative-per-user", type=int, default=10,
                        help="cap negative rows per user (sampled evenly)")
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

    crosswalk: dict[str, str] = {}
    conflicts = 0
    if args.links is not None:
        if args.catalogue is None:
            print("--links requires --catalogue", file=sys.stderr)
            return 1
        if not args.catalogue.is_file():
            print(f"catalogue not found: {args.catalogue}", file=sys.stderr)
            return 1
        if not args.links.is_file():
            print(f"MovieLens links file not found: {args.links}", file=sys.stderr)
            return 1
        try:
            crosswalk, conflicts = build_crosswalk(args.catalogue, args.links)
        except (ValueError, OSError) as exc:
            print(f"could not build MovieLens crosswalk: {exc}", file=sys.stderr)
            return 1
        if not crosswalk:
            print(
                "no catalogue titles matched MovieLens links.csv by exact MovieLens ID; "
                "refresh the Wikidata P14449 seed and re-import it before training",
                file=sys.stderr,
            )
            return 1
    else:
        # Curated catalogues may already carry an explicit MovieLens movieId.
        import json

        for record in json.loads(args.catalogue.read_text(encoding="utf-8")):
            for source_id in sorted(movielens_ids(record)):
                # Ambiguous direct aliases fail closed instead of selecting a
                # title arbitrarily.
                previous = crosswalk.get(source_id)
                if previous is not None and previous != str(record["id"]):
                    crosswalk[source_id] = ""
                elif previous != "":
                    crosswalk[source_id] = str(record["id"])

    positives: dict[str, list[str]] = {}
    negatives: dict[str, list[str]] = {}
    row_timestamps: dict[tuple[str, str], str] = {}
    skipped_neutral = 0
    skipped_unmapped = 0
    seen_pairs: set[tuple[str, str]] = set()

    with args.ratings.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = {"userId", "movieId", "rating"} - set(reader.fieldnames or [])
        if missing:
            print(f"{args.ratings} is missing columns: {sorted(missing)}", file=sys.stderr)
            return 1
        for row in reader:
            try:
                stars = float(row["rating"])
            except ValueError:
                continue
            weight = project_weight(stars)
            if weight is None:
                skipped_neutral += 1
                continue

            title_id = crosswalk.get(str(row["movieId"]))
            if not title_id:
                skipped_unmapped += 1
                continue

            user_id = f"ml-{row['userId']}"
            pair = (user_id, title_id)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            row_timestamps[pair] = timestamp_utc(row.get("timestamp"))
            (positives if weight > 0 else negatives).setdefault(user_id, []).append(title_id)

    rows: list[tuple[str, str, float]] = []
    for user_id, title_ids in positives.items():
        for title_id in title_ids[: args.positive_per_user]:
            rows.append((user_id, title_id, 1.0))
    for user_id, title_ids in negatives.items():
        # Evenly spaced sample rather than the first N, so the negatives are
        # not systematically the user's earliest (lowest-id) ratings.
        cap = args.negative_per_user
        stride = max(1, len(title_ids) // cap) if cap else 1
        for title_id in title_ids[::stride][:cap]:
            rows.append((user_id, title_id, -1.0))

    if not rows:
        print("no usable interactions produced", file=sys.stderr)
        return 1

    rows.sort()                       # deterministic file for a deterministic fit
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        # Keep provenance and chronology in the derived training view.  A
        # blank/invalid source timestamp remains visible to the temporal
        # evaluator instead of being silently relabelled as first-party data.
        writer.writerow(["user_id", "title_id", "weight", "ts_utc", "source"])
        for user_id, title_id, weight in rows:
            writer.writerow([
                user_id, title_id, weight,
                row_timestamps.get((user_id, title_id), ""), "movielens",
            ])

    per_user = Counter(user_id for user_id, _, _ in rows)
    print(f"wrote {args.out}")
    print(f"  rows:            {len(rows)}")
    print(f"  users:           {len(per_user)}")
    print(f"  positives:       {sum(1 for _, _, w in rows if w > 0)}")
    print(f"  negatives:       {sum(1 for _, _, w in rows if w < 0)}")
    print(f"  neutral (dropped): {skipped_neutral}")
    if crosswalk:
        print(f"  mapped MovieLens titles: {len(crosswalk)}")
        print(f"  unmapped interactions:  {skipped_unmapped}")
        if conflicts:
            print(f"  ambiguous/conflicting links skipped: {conflicts}")
    else:
        print("  no --catalogue crosswalk: title ids are raw MovieLens ids,")
        print("  so train_stage1.py will reject them against the real catalogue.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
